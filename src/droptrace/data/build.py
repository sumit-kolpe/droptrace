"""Build the base warehouse from real shop events.

Source: REES46 cosmetics store, October 2019 to February 2020 (about 20.7M events).

What is real: sessions, timing, views, carts, purchases, prices, product categories.
What is simulated: device, channel, region, payment method, checkout starts and department names
(the source has numeric category ids only, so whole categories are grouped into named departments).
The public data does not include those columns, so I assign them with a fixed hash. The same
input always gives the same warehouse.
"""
import urllib.request

import duckdb

from droptrace.config import settings

MONTHS = ["2019-Oct", "2019-Nov", "2019-Dec", "2020-Jan", "2020-Feb"]
URL = "https://data.rees46.com/datasets/cosmetics/{m}.csv.gz"


def download() -> None:
    settings.raw_dir.mkdir(parents=True, exist_ok=True)
    for m in MONTHS:
        target = settings.raw_dir / f"{m}.csv.gz"
        if not target.exists():
            print("downloading", m)
            urllib.request.urlretrieve(URL.format(m=m), target)


def _bucket(key: str, salt: str) -> str:
    """SQL for a stable pseudo-random number in [0, 1)."""
    return f"((hash({key} || '{salt}') % 1000000) / 1000000.0)"


def _pick(roll: str, options: list[tuple[str, float]]) -> str:
    """SQL CASE that maps a roll in [0, 1) to a weighted option."""
    total, parts = 0.0, []
    for name, weight in options[:-1]:
        total += weight
        parts.append(f"WHEN {roll} < {total:.4f} THEN '{name}'")
    return f"CASE {' '.join(parts)} ELSE '{options[-1][0]}' END"


# Buyers and browsers get different channel mixes, so channels convert at different rates.
CHANNEL_BUYER = [("organic", .30), ("paid_search", .24), ("email", .20), ("direct", .20), ("paid_social", .06)]
CHANNEL_BROWSER = [("organic", .32), ("paid_search", .20), ("email", .07), ("direct", .16), ("paid_social", .25)]
DEVICE = [("ios_app", .30), ("android_app", .33), ("desktop", .22), ("mobile_web", .15)]
REGION = [("west", .28), ("south", .30), ("northeast", .24), ("midwest", .18)]
PAYMENT = [("card", .52), ("digital_wallet", .24), ("paypal", .16), ("pay_later", .08)]
DEPARTMENT = [("nails", .30), ("skincare", .22), ("hair", .20), ("makeup", .16), ("tools", .12)]


def build() -> None:
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    settings.warehouse.unlink(missing_ok=True)
    con = duckdb.connect(str(settings.warehouse))
    con.execute("SET threads=2; SET memory_limit='4GB'")
    con.execute(f"""
        CREATE TEMP TABLE ev AS
        SELECT CAST(left(event_time, 19) AS TIMESTAMP) ts, event_type,
               {_pick(_bucket('CAST(category_id AS VARCHAR)', 'dep6'), DEPARTMENT)} AS department, price, user_id, user_session
        FROM read_csv('{settings.raw_dir}/*.csv.gz', header=true,
             types={{'event_time':'VARCHAR','category_id':'BIGINT','product_id':'BIGINT','price':'DOUBLE','user_id':'BIGINT'}})
        WHERE user_session IS NOT NULL AND price > 0
    """)
    # A session gets the department it engaged with most. Purchases weigh more than carts and views.
    con.execute("""
        CREATE TEMP TABLE sb AS
        SELECT user_session, department
        FROM (SELECT user_session, department,
                     sum(CASE event_type WHEN 'purchase' THEN 100 WHEN 'cart' THEN 10 ELSE 1 END) w
              FROM ev GROUP BY 1, 2)
        QUALIFY row_number() OVER (PARTITION BY user_session ORDER BY w DESC, department) = 1
    """)
    con.execute("""
        CREATE TEMP TABLE s AS
        SELECT user_session, any_value(user_id) uid, CAST(min(ts) AS DATE) AS day,
               count(*) FILTER (event_type='view') AS views,
               count(*) FILTER (event_type='cart') > 0 AS carted,
               count(*) FILTER (event_type='purchase') > 0 AS purchased,
               count(*) FILTER (event_type='purchase') AS units,
               coalesce(sum(price) FILTER (event_type='purchase'), 0) AS revenue
        FROM ev GROUP BY 1
    """)
    u, k = "CAST(uid AS VARCHAR)", "user_session"
    con.execute(f"""
        CREATE TABLE sessions AS
        WITH d AS (
          SELECT hash(user_session) AS session_id, day, department,
                 {_pick(_bucket(u, 'dev'), DEVICE)} AS device,
                 {_pick(_bucket(u, 'reg'), REGION)} AS region,
                 CASE WHEN purchased THEN {_pick(_bucket(k, 'ch'), CHANNEL_BUYER)}
                      ELSE {_pick(_bucket(k, 'ch'), CHANNEL_BROWSER)} END AS channel,
                 views, (carted OR purchased) AS carted,
                 (purchased OR (carted AND {_bucket(k, 'co')} < 0.12)) AS checkout,
                 purchased, units, revenue, {_pick(_bucket(k, 'pay'), PAYMENT)} AS pm
          FROM s JOIN sb USING (user_session))
        SELECT * EXCLUDE (pm), CASE WHEN checkout THEN pm END AS payment_method FROM d ORDER BY day
    """)
    # List price by department and day, from what shoppers actually saw.
    con.execute("""
        CREATE TABLE catalog AS
        SELECT CAST(ts AS DATE) AS day, department,
               round(median(price), 2) AS list_price
        FROM ev GROUP BY 1, 2 ORDER BY 1, 2
    """)
    print(con.sql("SELECT count(*) sessions, sum(purchased::INT) orders, round(sum(revenue)) revenue, min(day), max(day) FROM sessions"))
    con.close()


if __name__ == "__main__":
    download()
    build()
