import json,time,unittest
from test_bot_control import BotTests
class CardDiagnosticTests(BotTests):
 def test_metadata_only(self):
  self.private_scope();e={'operator_id':'ou_boss','chat_id':'oc_private','type':'card.action.trigger','host':'im_message','action_tag':'button','timestamp':str(int(time.time()*1000000)),'token':'DO_NOT_STORE','form_value':'DO_NOT_STORE','card_content':'DO_NOT_STORE'}
  self.bot.handle_card(e);raw=(self.bot.root/'card-validation.json').read_text();d=json.loads(raw)
  self.assertTrue(d['owner_private_match']);self.assertEqual(d['timestamp_digits'],16)
  for secret in ('DO_NOT_STORE','ou_boss','oc_private','token','form_value','card_content'):self.assertNotIn(secret,raw)
 def test_other_user_not_recorded(self):
  self.private_scope();self.bot.handle_card({'operator_id':'ou_other','chat_id':'oc_private'});self.assertFalse((self.bot.root/'card-validation.json').exists())
