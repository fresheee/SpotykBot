import os,tempfile,time,json,hashlib,hmac,unittest
from urllib.parse import urlencode
from unittest.mock import patch
from pathlib import Path
TEMP=tempfile.TemporaryDirectory(); os.environ.update(DATA_DIR=TEMP.name,BOT_TOKEN='123:test',OWNER_ID='42',CHANNEL_ID='-100123')
import server as s
class Tests(unittest.TestCase):
 def setUp(self):
  s.DB=Path(TEMP.name)/'test.sqlite'; s.DB.unlink(missing_ok=True); s.init()
 def test_auth(self):
  d={'auth_date':str(int(time.time())),'user':json.dumps({'id':42}),'query_id':'abc'}
  sign=lambda d:hmac.new(hmac.new(b'WebAppData',s.TOKEN.encode(),hashlib.sha256).digest(),'\n'.join(f'{k}={v}' for k,v in sorted(d.items())).encode(),hashlib.sha256).hexdigest()
  self.assertTrue(s.validate_init(urlencode(dict(d,hash=sign(d)))))
  d['user']=json.dumps({'id':43}); self.assertFalse(s.validate_init(urlencode(dict(d,hash=sign(d)))))
  self.assertFalse(s.validate_init('hash=bad')); self.assertTrue(s.session_ok(s.make_session()));self.assertFalse(s.session_ok(s.make_session()+'x'))
 def test_range(self):
  self.assertEqual(s.byte_range('bytes=10-19',100),(10,19,206)); self.assertEqual(s.byte_range('bytes=-10',100),(90,99,206)); self.assertEqual(s.byte_range(None,100),(0,99,200))
  with self.assertRaises(ValueError):s.byte_range('bytes=100-',100)
 def test_url(self):
  self.assertEqual(s.spotify_url('https://open.spotify.com/album/'+22*'A'+'?si=1'),'https://open.spotify.com/album/'+22*'A')
  with self.assertRaises(ValueError):s.spotify_url('https://evil.com/track/'+22*'A')
 def test_index(self):
  msg={'message_id':7,'audio':{'file_unique_id':'abc','file_id':'f','file_size':100,'title':'T','performer':'Artist'}}
  self.assertTrue(s.register_audio(msg,'Album'));self.assertFalse(s.register_audio(msg));self.assertIn('artist',s.preferences()['follow'])
  with s.conn() as c:self.assertEqual(c.execute('SELECT album FROM tracks').fetchone()[0],'Album')
 def test_http(self):
  import threading,requests
  http=s.ThreadingHTTPServer(('127.0.0.1',0),s.Handler); t=threading.Thread(target=http.serve_forever,daemon=True);t.start()
  u='http://127.0.0.1:'+str(http.server_port)
  try:
   self.assertEqual(requests.get(u+'/health').status_code,200);self.assertEqual(requests.get(u+'/api/library').status_code,401)
   h={'Cookie':'music_session='+s.make_session()};self.assertEqual(requests.get(u+'/api/library',headers=h).json()['tracks'],[])
   self.assertEqual(requests.post(u+'/api/import',headers=h,json={'authorized':False}).status_code,400)
  finally:http.shutdown();http.server_close()
if __name__=='__main__':unittest.main()
