
TiDB (TiFlash) をつかって、
python の SQLAlchemy で下記のソリューションを実験して、
実現可能性を検証してください。
python code と試験手順（readme.md)を用意してください。

この設計の思想は、ECシナリオを想定して、在庫数の減算処理になるべくロックをしないため、在庫数の増減レコードで実現してみます。

# 注意すること: 

tidb(tiflash) のローカル環境が用意されてあります：
```
mysql -uroot --password= -h127.0.0.1 -P4000 --comments test
```

tiflash を使って insert into ... select ... のSQL文を実行する際に、tiflash-results-materialization　という機能を使う必要があります。
tiflash-results-materialization　の使用条件：

1. select SQL文に関係あるすべてのテーブルを tiflash replica を持つこと
   ALTER TABLE xxx SET TIFLASH REPLICA 1; で設定可能、replica が完全にできるまで時間がかかります（数分間単位）
   select AVAILABLE,PROGRESS from INFORMATION_SCHEMA.TIFLASH_REPLICA where TABLE_NAME = 'xxx' ; で確認可能
2. set session sql_mode = ... ( select @@sql_mode; の結果を見て、 STRICT_TRANS_TABLES と STRICT_ALL_TABLES があれば削除 )

python 環境
```
python3 -m venv ~/venvs/sql
source ~/venvs/sql/bin/activate
```

# ソリューション

=============================
[作成した具体例]
- items テーブル (商品テーブル: 商品情報が格納されている)
- stock_moves テーブル (在庫移動テーブル: 0:00:00~23:59:59までの1日のデータ / 入庫は+stock_increment、出庫は-stock_incrementで追記していきます)
        - TiFlashへレプリケーション設定: 在庫移動テーブルにTiFlashを付け、在庫移動履歴テーブルへのデータ投入時などにも利用
- stock_moves_history テーブル (在庫移動履歴テーブル: 過去の在庫情報を履歴として保存する)
        - TiFlashへレプリケーション設定: 在庫移動履歴テーブルにTiFlashを付け、過去の在庫同行などを分析する際に利用可能です。
=============================

```
-- 商品テーブル
CREATE TABLE items (
item_id INT PRIMARY KEY,
item_code VARCHAR(64) UNIQUE NOT NULL,
name VARCHAR(255) NOT NULL
);

-- 在庫移動テーブル [0:00:00~23:59:59までの1日のデータ]
CREATE TABLE stock_moves (
stock_moves_id BIGINT AUTO_INCREMENT,
item_id INT NOT NULL,
stock_increment INT NOT NULL DEFAULT 0, -- (入庫なら+、出庫なら-)
date DATE NOT NULL,
updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
PRIMARY KEY (date, item_id, stock_moves_id) -- 複合主キー
);

-- 在庫移動履歴テーブル [過去の在庫情報を履歴として保存する]
CREATE TABLE stock_moves_history (
stock_moves_history_id BIGINT AUTO_INCREMENT,
item_id INT NOT NULL,
sum_stock_increment INT NOT NULL DEFAULT 0,
date DATE NOT NULL,
updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
PRIMARY KEY (item_id, date) -- 複合主キー
);

-- 初期商品情報の投入
> INSERT INTO items VALUES (101, 'SAKE-101', '純米大吟醸 720ml');

-- 初期在庫100本を追加
> INSERT INTO stock_moves (item_id, stock_increment, date) VALUES (101, 100, CURRENT_DATE);

-- （分析用途）TiFlashレプリカを付与
> ALTER TABLE stock_moves SET TIFLASH REPLICA 2;
> ALTER TABLE stock_moves_history SET TIFLASH REPLICA 2;
```

# 具体例

## 例: 入庫処理
```
> BEGIN;
> INSERT INTO stock_moves (item_id, stock_increment, date) VALUES (101, 10, CURRENT_DATE);
> COMMIT;
```

# 例: 出庫の時の処理
①: stock_movesテーブルのみだと、昨日の最終時点のデータは保持していないので、一度、stock_moves_historyテーブルから昨日の最終的な在庫数を取得。
②: そこから、stock_movesテーブルの入出庫の動きをSUMしたものと、①で取得した在庫数を計算して、合算するとそれが現時点での在庫数となる。(DateはLast_dateより大きいWhere句で良い。)

-- 出庫

### 例: 事前確認（ロック無し）アプリ側での判断を入れるパターン
```
> SELECT
-- ①の処理
IFNULL((SELECT sum_stock_increment FROM stock_moves_history WHERE item_id = 101 AND date = CURRENT_DATE - INTERVAL 1 DAY),0)
+
-- ②の処理
IFNULL((SELECT SUM(stock_increment) FROM stock_moves WHERE item_id = 101 AND date = CURRENT_DATE ), 0) AS stock_total_count;

-- アプリ側で stock_total_count >= 出庫数 を確認してから出庫処理

```
BEGIN;
INSERT INTO stock_moves (item_id, stock_increment, date) VALUES (101, -20, CURRENT_DATE);
COMMIT;
```

### 例: DB側で“在庫数が足りる時だけ挿入”する1ラインのクエリ
```
BEGIN;

INSERT INTO stock_moves (item_id, stock_increment, date)
SELECT 101, -10, CURRENT_DATE
WHERE
IFNULL((
SELECT sum_stock_increment
FROM stock_moves_history
WHERE item_id = 101
AND date = CURRENT_DATE - INTERVAL 1 DAY
), 0)
+
IFNULL((
SELECT SUM(stock_increment)
FROM stock_moves
WHERE item_id = 101
AND date = CURRENT_DATE
), 0) >= 10;

COMMIT;
```

## 例: 当日の増減を確認する場合
```

/*+ READ_FROM_STORAGE(TIFLASH[stock_moves]) */を含めて実行することにより強制的にTiFlash内のデータから取得する動きとなります。
/*+ READ_FROM_STORAGE(TIFLASH[stock_moves]) */

SELECT
item_id,
SUM(stock_increment) AS stock_increment_history
FROM stock_moves
WHERE date = CURRENT_DATE
GROUP BY updated_at, item_id
ORDER BY updated_at ASC, item_id;
```

## 例: TiFlashで「毎分集計」や「時点在庫」を可視化。在庫移動履歴テーブルへ日時バッチを用いて一括でデータをInsertする際にも、在庫移動テーブルからの読み取り時に効果を発揮
下記のInsert INTO SELECTのSELECT時にTiFlashの利用が可能となります。(TiFlash Result materialization機能が使用可能)
対象日例 '2025-09-10'の終値をUPSERTします。
```
BEGIN;

/*+ READ_FROM_STORAGE(TIFLASH[stock_moves]) */
INSERT INTO stock_moves_history (item_id, date, sum_stock_increment)
SELECT
sm.item_id,
'2025-09-10' AS date,
IFNULL((
SELECT h.sum_stock_increment
FROM stock_moves_history h
WHERE h.item_id = sm.item_id
AND h.date = '2025-09-10' - INTERVAL 1 DAY
), 0) + IFNULL(SUM(sm.stock_increment), 0) AS closing_d
FROM stock_moves sm
WHERE sm.date = '2025-09-10'
GROUP BY sm.item_id
ON DUPLICATE KEY UPDATE
sum_stock_increment = VALUES(sum_stock_increment),
updated_at = CURRENT_TIMESTAMP;

COMMIT;
```

## 入出庫合計 これを毎分バッチ処理等で実施

```
SELECT /*+ READ_FROM_STORAGE(TIFLASH[stock_moves]) */
item_id,
SUM(stock_increment) as stock_level
FROM stock_moves
WHERE date = '2025-09-10'
GROUP BY item_id;

```

