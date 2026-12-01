INSERT INTO currencies(code,name) VALUES ('CZK','Koruna'),('EUR','Euro');
INSERT INTO exchange_rates(currency_code,rate_date,rate) VALUES ('EUR','2026-01-01',25);   -- 1 EUR = 25 Kč
INSERT INTO account_types(name) VALUES ('Investment');
-- Product classes and subclasses come from sql/projection.sql (equity = id 1).
INSERT INTO regions(code,name) VALUES ('europe','Europe');
INSERT INTO asset_classes(code,name) VALUES ('real_estate','Real estate');
INSERT INTO asset_subclasses(asset_class_id,code,name) VALUES (1,'house','House');
INSERT INTO liability_types(code,name) VALUES ('mortgage','Mortgage');
INSERT INTO flow_types(code,name,direction) VALUES ('deposit','Deposit','deposit'),('withdrawal','Withdrawal','withdrawal');
INSERT INTO institutions(advisor_id,name) VALUES (NULL,'Shared'),(1,'Alice'),(2,'Bob');
INSERT INTO buckets(advisor_id,name) VALUES (NULL,'Shared'),(1,'Alice'),(2,'Bob');
INSERT INTO products(advisor_id,title,product_class_id,currency_code,producer_id)
VALUES (NULL,'Shared',1,'CZK',1),(1,'Alice',1,'CZK',2),(2,'Bob',1,'CZK',3);
INSERT INTO clients(advisor_id,first_name,last_name)
VALUES (1,'Alice','Client'),(2,'Bob','Client'),(3,'Admin','Client');
INSERT INTO assets(advisor_id,currency_code,title,purchase_value,asset_subclass_id)
VALUES (1,'CZK','Alice house',100,1),(2,'CZK','Bob house',200,1);
INSERT INTO asset_valuations(asset_id,currency_code,valuation_date,value)
VALUES (1,'CZK','2026-09-30',110),(2,'CZK','2026-09-30',220);
INSERT INTO accounts(advisor_id,account_number,currency_code,institution_id)
VALUES (1,'A','CZK',2),(2,'B','CZK',3),(3,'C','CZK',1);
INSERT INTO liabilities(advisor_id,title,liability_type_id,currency_code,principal_amount,collateral_asset_id)
VALUES (1,'Alice loan',1,'CZK',50,1),(2,'Bob loan',1,'CZK',50,2);
INSERT INTO account_products(account_id,product_id,currency_code,bucket_id)
VALUES (1,2,'CZK',2),(2,3,'CZK',3),(3,1,'CZK',1);
INSERT INTO account_ownership(account_id,client_id) VALUES (1,1),(2,2),(3,3);
INSERT INTO asset_ownership(asset_id,client_id) VALUES (1,1),(2,2);
INSERT INTO liability_ownership(liability_id,client_id) VALUES (1,1),(2,2);
INSERT INTO liability_balances(liability_id,balance_date,balance) VALUES (1,'2026-01-01',50),(2,'2026-01-01',50);
INSERT INTO account_product_flows(account_product_id,currency_code,flow_type_id,flow_date,value)
VALUES (1,'CZK',1,'2026-01-01',100),(2,'CZK',1,'2026-01-01',200);
INSERT INTO account_product_valuations(account_product_id,currency_code,valuation_date,value)
VALUES (1,'CZK','2026-09-30',110),(2,'CZK','2026-09-30',220);
INSERT INTO product_subclass_weights(product_id,product_subclass_id,as_of_date,weight)
SELECT p, (SELECT id FROM product_subclasses WHERE code = 'equity_europe'), '2026-01-01', 1
FROM unnest(ARRAY[1, 2, 3]) AS p;
INSERT INTO product_region_weights(product_id,region_id,as_of_date,weight)
VALUES (1,1,'2026-01-01',1),(2,1,'2026-01-01',1),(3,1,'2026-01-01',1);
INSERT INTO product_currency_weights(product_id,currency_code,as_of_date,weight)
VALUES (1,'CZK','2026-01-01',1),(2,'CZK','2026-01-01',1),(3,'CZK','2026-01-01',1);
INSERT INTO account_product_metrics(account_product_id,advisor_id,as_of_date,currency_code,end_value)
VALUES (1,1,'2026-09-30','CZK',110),(2,2,'2026-09-30','CZK',220);
INSERT INTO rpt_portfolio_products(
    advisor_id,client_id,account_id,account_product_id,product_id,currency_code,as_of_date,end_value,xirr
) VALUES (1,1,1,1,2,'CZK','2026-09-30',110,0.1234567891),
         (2,2,2,2,3,'CZK','2026-09-30',220,0.2),
         (1,1,1,1,2,'EUR','2026-09-30',4.4,0.1);

UPDATE rpt_portfolio_products SET gain_1y=10.123456789123456789, twr_3y_annualized=0.0612345678
WHERE client_id=1 AND currency_code='CZK';

INSERT INTO rpt_portfolio_summary(
    advisor_id,client_id,currency_code,as_of_date,end_value,account_count,product_count,
    active_product_count,oldest_end_value_date,gain_1y,twr_3y_annualized
) VALUES (1,1,'CZK','2026-09-30',110.123456789123456789,1,2,1,'2026-09-15',10.123456789123456789,0.0612345678),
         (2,2,'CZK','2026-09-30',220,1,1,1,'2026-09-30',NULL,NULL),
         (1,1,'EUR','2026-09-30',4.4,1,2,1,'2026-09-15',NULL,NULL);

INSERT INTO rpt_product_timeseries(
    advisor_id,client_id,account_product_id,currency_code,value_date,value,cum_deposits,drawdown
) VALUES (1,1,1,'CZK','2026-09-30',110.123456789123456789,100,-0.0123456789),
         (1,1,1,'CZK','2026-01-01',101,100,NULL),
         (2,2,2,'CZK','2026-09-30',220,200,0),
         (1,1,1,'EUR','2026-09-30',4.4,4,NULL);

INSERT INTO rpt_portfolio_timeseries(
    advisor_id,client_id,currency_code,value_date,value,cum_deposits,drawdown
) SELECT advisor_id,client_id,currency_code,value_date,value,cum_deposits,drawdown
  FROM rpt_product_timeseries;

