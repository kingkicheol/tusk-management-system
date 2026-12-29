import json
import time
import unittest
from unittest.mock import Mock, patch

from robot_feed import RobotFeed, normalize_robots


class RobotFeedTests(unittest.TestCase):
    def test_pose_validation_and_identity(self):
        robots=normalize_robots({'code':200,'data':[
            {'id':34026,'mapId':5,'x':0,'y':'1.5','theta':-179},
            {'id':'bad','x':None,'y':0,'theta':0},
            {'id':'bad2','x':'NaN','y':0,'theta':0},
        ]})
        self.assertEqual(len(robots),1)
        self.assertEqual(robots[0]['id'],'34026')
        self.assertEqual(robots[0]['mapId'],'5')
        self.assertEqual(robots[0]['y'],1.5)
        with self.assertRaises(ValueError):
            normalize_robots({'code':400,'msg':'rate limited'})

    def feed(self):
        cfg={'host':'localhost','port':7777,'scheme':'http'}
        rpc=Mock(return_value=[{'id':'R1','mapId':'5','x':1,'y':2,'theta':90}])
        feed=RobotFeed(lambda:cfg,rpc)
        feed.key=('localhost',7777,'http')
        feed.last_client=time.monotonic()
        return feed,rpc

    def stop_after_tick(self,feed):
        def stop(_seconds):
            feed.last_client=-1000
        return patch('robot_feed.time.sleep',side_effect=stop)

    def test_websocket_subscription_and_cached_clients(self):
        feed,rpc=self.feed()
        sock=Mock()
        sock.recv.return_value=json.dumps([{'id':'R1','mapId':'5','x':1,'y':2,'theta':90}])
        with patch('robot_feed.websocket.create_connection',return_value=sock) as connect,self.stop_after_tick(feed):
            feed._run()
        sock.send.assert_called_once_with('all_device_info')
        sock.close.assert_called_once()
        rpc.assert_not_called()
        self.assertEqual(feed.snapshot['source'],'websocket')
        feed.thread=Mock()
        feed.thread.is_alive.return_value=True
        one,two=feed.read(),feed.read()
        self.assertEqual(one,two)
        self.assertEqual(connect.call_count,1)

    def test_http_fallback_and_failure_preserves_position(self):
        feed,rpc=self.feed()
        with patch('robot_feed.websocket.create_connection',side_effect=OSError('no websocket')),self.stop_after_tick(feed):
            feed._run()
        rpc.assert_called_once()
        self.assertEqual(feed.snapshot['source'],'http')
        stamp=feed.snapshot['receivedAt']
        feed.last_client=time.monotonic()
        rpc.side_effect=TimeoutError('offline')
        with patch('robot_feed.websocket.create_connection',side_effect=OSError('no websocket')),self.stop_after_tick(feed):
            feed._run()
        self.assertEqual(feed.snapshot['robots'][0]['x'],1)
        self.assertEqual(feed.snapshot['receivedAt'],stamp)
        self.assertIn('offline',feed.snapshot['error'])

    def test_session_token_is_used_for_websocket_and_reconnects_after_change(self):
        feed, rpc = self.feed()
        token = ['first-token']
        feed.token_provider = lambda cfg: token[0]
        first, second = Mock(), Mock()
        payload = json.dumps([{'id':'R1','mapId':'5','x':1,'y':2,'theta':90}])
        first.recv.return_value = second.recv.return_value = payload
        ticks = 0
        def tick(_seconds):
            nonlocal ticks
            ticks += 1
            if ticks == 1:
                token[0] = 'second-token'
            else:
                feed.last_client = -1000
        with patch('robot_feed.websocket.create_connection', side_effect=[first, second]) as connect, patch('robot_feed.time.sleep', side_effect=tick):
            feed._run()
        self.assertEqual(connect.call_count, 2)
        self.assertEqual(connect.call_args_list[0].kwargs['header'], ['Authorization: Bearer first-token'])
        self.assertEqual(connect.call_args_list[1].kwargs['header'], ['Authorization: Bearer second-token'])
        first.close.assert_called()


if __name__=='__main__':
    unittest.main()
