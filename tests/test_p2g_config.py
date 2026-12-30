import copy
import unittest
from unittest.mock import Mock
from p2g_config import validate_append_config


class AppendConfigTests(unittest.TestCase):
    def setUp(self):
        self.cfg=dict(host='server',port=7777)
        self.data=dict(name='PICK',taskLegoDetails=[dict(idx=1,taskActions=['pick'],nodeMap={'BEFORE_LEAVE':dict(
            hooks=[dict(name='robot_pick',hookType='robot',robotAction='pick'),dict(name='wait_append',hookType='continueTask',taskType='append')],
            hookChain='(robot_pick, wait_append)')})])
        self.rpc=Mock(side_effect=lambda *args:self.data)

    def test_valid_pick_configuration_is_only_read(self):
        result=validate_append_config(self.rpc,self.cfg,'PICK')
        self.assertEqual(result,dict(configId='PICK',appendHook='wait_append',action='pick'))
        self.rpc.assert_called_once_with('/task/taskLego/getTaskLegoDetail?legoName=PICK',None,self.cfg)

    def test_missing_hook_ordinary_continue_skipped_or_unreferenced_never_passes(self):
        original=copy.deepcopy(self.data)
        for change in ('missing','continue','skip','unreferenced','reverse','parallel'):
            with self.subTest(change=change):
                self.data=copy.deepcopy(original)
                before=self.data['taskLegoDetails'][0]['nodeMap']['BEFORE_LEAVE']
                if change=='missing':before['hooks'].pop()
                if change=='continue':before['hooks'][-1]['taskType']='continue'
                if change=='skip':before['hooks'][-1]['skipTask']='true'
                if change=='unreferenced':before['hookChain']='(robot_pick)'
                if change=='reverse':before['hookChain']='(wait_append, robot_pick)'
                if change=='parallel':before['hookChain']='[robot_pick, wait_append]'
                with self.assertRaises(ValueError):validate_append_config(self.rpc,self.cfg,'PICK')

    def test_multi_step_def_is_not_accepted_as_only_pick(self):
        self.data['taskLegoDetails'].append(dict(idx=2,taskActions=['drop']))
        with self.assertRaises(ValueError):validate_append_config(self.rpc,self.cfg,'PICK')

    def test_paired_experiment_requires_append_hook_on_last_drop(self):
        drop=copy.deepcopy(self.data['taskLegoDetails'][0]);drop.update(idx=2,taskActions=['drop'])
        drop['nodeMap']['BEFORE_LEAVE']['hooks'][0]['robotAction']='drop'
        self.data['taskLegoDetails'].append(drop)
        self.assertEqual(validate_append_config(self.rpc,self.cfg,'PICK',paired=True)['action'],'drop')
        self.data['taskLegoDetails'][-1]['nodeMap']['BEFORE_LEAVE']['hooks'].pop()
        with self.assertRaises(ValueError):validate_append_config(self.rpc,self.cfg,'PICK',paired=True)


if __name__=='__main__':unittest.main()
