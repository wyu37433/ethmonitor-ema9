import os,sqlite3,unittest
from unittest import mock
from ethmonitor.feishu import Feishu

class FakeStore:
    def __init__(self):
        self.db=sqlite3.connect(':memory:');self.db.row_factory=sqlite3.Row
        self.db.executescript("CREATE TABLE events(id TEXT,symbol TEXT,text TEXT);CREATE TABLE deliveries(id TEXT,event_id TEXT);"
          "INSERT INTO events VALUES('eb','BTCUSDT','b'),('ee','ETHUSDT','e'),('ef','','f');"
          "INSERT INTO deliveries VALUES('db','eb'),('de','ee'),('df','ef');")

ENV={'FEISHU_APP_ID':'main','FEISHU_APP_SECRET':'ms','FEISHU_CHAT_ID':'oc_main',
     'FEISHU_BTCUSDT_APP_ID':'btc','FEISHU_BTCUSDT_APP_SECRET':'bs','FEISHU_BTCUSDT_CHAT_ID':'oc_btc'}

class SymbolRouteTest(unittest.TestCase):
    def run_send(self,key,env=ENV):
        calls=[]
        def post(path,payload,token=None):
            calls.append((path,payload,token))
            return {'code':0,'tenant_access_token':'tok-'+payload.get('app_id',''),'expire':7200} if 'auth' in path else {'code':0}
        bot=Feishu(None,FakeStore())
        with mock.patch.dict(os.environ,env,clear=True),mock.patch.object(bot,'post',side_effect=post):
            bot.send('hello',key);bot.send('again',key)
        return calls
    def test_btc_goes_to_btc_bot(self):
        c=self.run_send('db')
        self.assertEqual(c[0][1]['app_id'],'btc');self.assertEqual(c[1][1]['receive_id'],'oc_btc');self.assertEqual(c[1][2],'tok-btc')
        self.assertEqual(len(c),3)  # token cached for second send
        self.assertLessEqual(len(c[1][1]['uuid']),50)
    def test_eth_and_unscoped_use_default(self):
        for key in ('de','df'):
            c=self.run_send(key)
            self.assertEqual(c[0][1]['app_id'],'main');self.assertEqual(c[1][1]['receive_id'],'oc_main')
    def test_btc_without_route_env_uses_default(self):
        env={k:v for k,v in ENV.items() if 'BTCUSDT' not in k}
        self.assertEqual(self.run_send('db',env)[1][1]['receive_id'],'oc_main')
    def test_route_failure_raises(self):
        bot=Feishu(None,FakeStore())
        with mock.patch.dict(os.environ,ENV,clear=True),mock.patch.object(bot,'post',side_effect=[{'code':0,'tenant_access_token':'t','expire':7200},{'code':99991663}]):
            with self.assertRaises(RuntimeError):bot.send('x','db')
        self.assertNotIn('btc',bot.route_tokens)

if __name__=='__main__':unittest.main()
