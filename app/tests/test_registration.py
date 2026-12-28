import base64,gzip,json,unittest
from urllib.parse import urlparse,parse_qs
from unittest.mock import patch
from ethmonitor.registration_worker import ADDONS
from ethmonitor.vendor.registration import _RegistrationFlow,_SyncFlow

class RegistrationTests(unittest.TestCase):
 def test_exact_minimal_grant_in_official_url(self):
  flow=_RegistrationFlow(None,None,'ethmonitor','https://accounts.feishu.cn','https://accounts.larksuite.com',addons=ADDONS,create_only=True)
  query=parse_qs(urlparse(flow._build_qr_url('https://open.feishu.cn/page/cli?user_code=TEST')).query)
  token=query['addons'][0];decoded=json.loads(gzip.decompress(base64.urlsafe_b64decode(token+'='*((-len(token))%4))))
  self.assertEqual(decoded,ADDONS);self.assertIs(decoded['preset'],False)
  self.assertEqual(len(decoded['scopes']['tenant']),3);self.assertNotIn('user',decoded['scopes']);self.assertEqual(query['createOnly'],['true']);self.assertNotIn('clientID',query)
 def test_http_bounded_no_redirect(self):
  f=_SyncFlow(None,None,None,None,'https://accounts.feishu.cn','https://accounts.larksuite.com')
  with patch('ethmonitor.vendor.registration.requests.post') as post:
   f._post({'action':'init'})
   self.assertEqual(post.call_args.kwargs['timeout'],15);self.assertFalse(post.call_args.kwargs['allow_redirects'])
