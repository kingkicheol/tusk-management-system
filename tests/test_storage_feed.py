import unittest
from unittest.mock import Mock

from storage_feed import StorageFeed


class StorageTests(unittest.TestCase):
    def setUp(self):
        self.cfg={'host':'localhost','port':7777,'scheme':'http'}
        self.rpc=Mock(return_value=[{'name':'a1','carrierId':None,'lockStatus':'unlock'},{'name':'a2','carrierId':'1','lockStatus':'lock'},{'name':'a3','carrierId':''},{'name':'a4'}])
        self.feed=StorageFeed(lambda:self.cfg,self.rpc)

    def test_shared_map_scoped_cache_and_cargo_semantics(self):
        one=self.feed.read('M')
        two=self.feed.read('M')
        self.assertEqual(one,two)
        self.rpc.assert_called_once_with('/rpc/storage/info',{'mapNames':['M']},self.cfg)
        self.assertTrue(one['storages'][0]['known'])
        self.assertIsNone(one['storages'][0]['carrierId'])
        self.assertEqual(one['storages'][1]['carrierId'],'1')
        self.assertEqual(one['storages'][2]['carrierId'],'')
        self.assertFalse(one['storages'][3]['known'])
        self.assertEqual(one['storages'][0]['lockStatus'],'unlock')
        self.assertEqual(one['storages'][1]['lockStatus'],'lock')
        self.assertIsNone(one['storages'][2]['lockStatus'])
        self.feed.read('OTHER')
        self.assertEqual(self.rpc.call_count,2)

    def test_failure_preserves_timestamp_and_retries_later(self):
        old=self.feed.read('M')
        for entry in self.feed.cache.values():entry['nextRead']=0
        self.rpc.side_effect=TimeoutError('lost connection')
        result=self.feed.read('M')
        self.assertEqual(result['receivedAt'],old['receivedAt'])
        self.assertEqual(result['storages'],old['storages'])
        self.assertIn('lost connection',result['error'])
        self.feed.read('M')
        self.assertEqual(self.rpc.call_count,2)

    def test_server_change_does_not_reuse_old_storage(self):
        self.feed.read('M')
        self.cfg=self.cfg|{'host':'another-host'}
        self.rpc.return_value=[]
        result=self.feed.read('M')
        self.assertEqual(result['storages'],[])
        self.assertEqual(self.rpc.call_count,2)
