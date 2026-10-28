import contextlib
import io
import json
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from arena import Arena, canonical, promotion_note, prepull_damage_note
from collect_prompt_results import aggregate, candidate_note, has_performance_followup
from search import agent_prompt, apply_suite_stop_policy, stop_marker, suite_stop_policy
from sim_cli import main as sim_main


class GoalDrivenSearchTests(unittest.TestCase):
    def arena(self, budget=None):
        arena = Arena.__new__(Arena)
        arena.agents = ['agent-01']
        arena.manifest = {'budget': budget, 'goal': ''}
        arena.agent_states = {'agent-01': 'Working'}
        arena.submissions = {'agent-01': {}}
        arena.best = {'agent-01': {'candidate_id': 'baseline', 'mean_dps': 100.0}}
        arena.baseline = {'mean_dps': 100.0, 'dps_values': [99.0, 101.0]}
        arena.baseline_id = 'baseline'
        arena.baseline_candidate = {}
        arena.rules = {}
        arena.names = {}
        arena.last_scored = {}
        arena.finished = threading.Event()
        arena.record = Mock()
        arena.publish = Mock()
        arena.root = Path('/unused')
        arena.fights = 2
        arena.cache = {}
        return arena

    def test_no_improvement_does_not_finish_the_search(self):
        arena = self.arena()
        arena.submissions['agent-01']['one'] = {'mean_dps': 99.0}
        result = arena.finish({'agent': 'agent-01'})
        self.assertEqual(result['state'], 'Working')
        self.assertFalse(result['finished'])
        self.assertFalse(arena.finished.is_set())

    def test_achieving_the_goal_finishes_without_a_minimum_count(self):
        arena = self.arena()
        arena.submissions['agent-01']['one'] = {'mean_dps': 101.0}
        arena.best['agent-01'] = {'candidate_id': 'one', 'mean_dps': 101.0}
        result = arena.finish({'agent': 'agent-01'})
        self.assertEqual(result['state'], 'Finished')
        self.assertTrue(result['finished'])
        self.assertTrue(arena.finished.is_set())

    def test_no_default_candidate_quota(self):
        arena = self.arena()
        arena.submissions['agent-01'] = {str(i): {'mean_dps': 99.0} for i in range(15)}
        arena.cache['next'] = {'dps_values': [99.0, 101.0], 'mean_dps': 100.0, 'seconds': 1.0}
        with patch('arena.canonical', return_value=({}, 'next')), \
             patch('arena.compare', return_value=[]), patch('arena.atomic_json'):
            result = arena.submit({'agent': 'agent-01', 'candidate': {}})
        self.assertEqual(result['evaluations_used'], 16)
        self.assertIsNone(result['budget'])
        self.assertEqual(arena.agent_states['agent-01'], 'Working')

    def test_multiple_corruption_ranks_are_scored_but_not_promoted(self):
        arena = self.arena()
        candidate = {'rotation': {'type': 'TypeAPL', 'priorityList': [
            {'action': {'castSpell': {'spellId': {'spellId': 11672}}}},
            {'action': {'castSpell': {'spellId': {'spellId': 6222}}}}]}}
        arena.cache['next'] = {'candidate_id': 'next', 'dps_values': [149.0, 151.0], 'mean_dps': 150.0, 'seconds': 1.0}
        with patch('arena.canonical', return_value=(candidate, 'next')), \
             patch('arena.compare', return_value=[]), patch('arena.atomic_json'):
            result = arena.submit({'agent': 'agent-01', 'candidate': candidate})
        self.assertFalse(result['promotion_eligible'])
        self.assertIn('Corruption', result['promotion_note'])
        self.assertEqual(result['mean_dps'], 150.0)
        self.assertEqual(arena.best['agent-01']['candidate_id'], 'baseline')
        self.assertEqual(arena.finish({'agent': 'agent-01'})['state'], 'Working')

    def test_frostfire_rank_stacking_is_quarantined(self):
        candidate={'rotation':{'type':'TypeAPL','priorityList':[
            {'action':{'castSpell':{'spellId':{'spellId':1237313}}}},
            {'action':{'castSpell':{'spellId':{'spellId':1237312}}}}]}}
        self.assertIn('Frostfire Bolt ranks',promotion_note(candidate))
        candidate['rotation']['priorityList'].pop()
        self.assertEqual('',promotion_note(candidate))

    def test_early_hostile_prepull_is_scored_but_not_promoted(self):
        arena = self.arena()
        candidate = {'rotation': {'type': 'TypeAPL', 'prepullActions': [
            {'doAtValue': {'const': {'val': '-59s'}},
             'action': {'castSpell': {'spellId': {'spellId': 603}}}}]}}
        arena.cache['next'] = {'candidate_id': 'next', 'dps_values': [139.0, 141.0], 'mean_dps': 140.0, 'seconds': 1.0}
        with patch('arena.canonical', return_value=(candidate, 'next')), \
             patch('arena.compare', return_value=[]), patch('arena.atomic_json'):
            result = arena.submit({'agent': 'agent-01', 'candidate': candidate})
        self.assertFalse(result['promotion_eligible'])
        self.assertIn('pre-pull', result['promotion_note'])
        self.assertEqual(arena.best['agent-01']['candidate_id'], 'baseline')

    def test_negative_damage_is_flagged_but_after_pull_projectile_is_not(self):
        log = '\n'.join([
            '[-0.30] [Mage] [Target 1] {SpellID: 10181} [DEBUG] AfterOutcome:1000.0',
            '[0.41] [Mage] [Target 1] {SpellID: 10181} Hit for 1000.000 damage',
            '[-3.50] [Warlock] [Target 1] {SpellID: 11668} Hit for 326.942 damage',
        ])
        self.assertEqual(prepull_damage_note(log),
                         'Hostile damage before the pull: [-3.50] [Warlock] [Target 1] {SpellID: 11668} Hit for 326.942 damage')
        self.assertEqual(prepull_damage_note('\n'.join(log.splitlines()[:2])), '')

    def test_immolate_cast_far_before_pull_is_not_eligible(self):
        candidate = {'rotation': {'type': 'TypeAPL', 'prepullActions': [
            {'doAtValue': {'const': {'val': '-5s'}},
             'action': {'castSpell': {'spellId': {'spellId': 11668}}}}]}}
        self.assertIn('pre-pull', promotion_note(candidate))

    def test_self_buff_and_shadow_bolt_precast_remain_eligible(self):
        candidate = {'rotation': {'type': 'TypeAPL', 'prepullActions': [
            {'doAtValue': {'const': {'val': '-10s'}},
             'action': {'castSpell': {'spellId': {'spellId': 18288}}}},
            {'doAtValue': {'const': {'val': '-2.5s'}},
             'action': {'castSpell': {'spellId': {'spellId': 11661}}}}]}}
        self.assertEqual(promotion_note(candidate), '')

    def test_hunters_mark_can_be_applied_before_combat(self):
        arena = self.arena()
        candidate = {'rotation': {'type': 'TypeAPL', 'prepullActions': [
            {'doAtValue': {'const': {'val': '-1.5s'}},
             'action': {'castSpell': {'spellId': {'spellId': 14325}}}}]}}
        arena.cache['next'] = {'candidate_id': 'next', 'dps_values': [101.0, 103.0], 'mean_dps': 102.0, 'seconds': 1.0}
        with patch('arena.canonical', return_value=(candidate, 'next')), \
             patch('arena.compare', return_value=[]), patch('arena.atomic_json'):
            result = arena.submit({'agent': 'agent-01', 'candidate': candidate})
        self.assertEqual(result['promotion_note'], '')
        self.assertTrue(result['promotion_eligible'])
        self.assertEqual(arena.best['agent-01']['candidate_id'], 'next')

    def test_one_corruption_rank_can_be_promoted(self):
        arena = self.arena()
        candidate = {'rotation': {'type': 'TypeAPL', 'priorityList': [
            {'action': {'castSpell': {'spellId': {'spellId': 11672}}}},
            {'action': {'multidot': {'spellId': {'spellId': 11672}}}}]}}
        arena.cache['next'] = {'candidate_id': 'next', 'dps_values': [101.0, 103.0], 'mean_dps': 102.0, 'seconds': 1.0}
        with patch('arena.canonical', return_value=(candidate, 'next')), \
             patch('arena.compare', return_value=[]), patch('arena.atomic_json'):
            result = arena.submit({'agent': 'agent-01', 'candidate': candidate})
        self.assertTrue(result['promotion_eligible'])
        self.assertEqual(arena.best['agent-01']['candidate_id'], 'next')

    def test_failed_agent_candidate_cannot_be_confirmed_or_promoted(self):
        arena = self.arena()
        with tempfile.TemporaryDirectory() as directory:
            arena.root = Path(directory)
            arena.agents = ['failed', 'finished']
            arena.agent_states = {'failed': 'Failed', 'finished': 'Finished'}
            arena.best = {}
            for agent, identity in [('failed', 'bad'), ('finished', 'good')]:
                folder = arena.root / 'evaluations' / identity
                folder.mkdir(parents=True)
                (folder / 'candidate.json').write_text(json.dumps({'id': identity}))
                arena.best[agent] = {'candidate_id': identity, 'candidate_file': str(folder / 'candidate.json')}
            arena.confirmed = {}
            arena.confirm_fights = 2
            arena.final_seed = 123
            arena.manifest.update({'confirmation_alpha': 0.05, 'min_gain_pct': None})
            arena.native_fights = 0
            results = {
                'baseline': {'candidate_id': 'baseline', 'mean_dps': 100.0, 'dps_values': [99.0, 101.0]},
                'bad': {'candidate_id': 'bad', 'mean_dps': 150.0, 'dps_values': [149.0, 151.0]},
                'good': {'candidate_id': 'good', 'mean_dps': 102.0, 'dps_values': [101.0, 103.0]},
            }
            arena.native = Mock(side_effect=lambda candidate, identity, seed, count, label: results[identity])
            with patch('arena.canonical', side_effect=lambda root, candidate: (candidate, candidate['id'])), \
                 patch('arena.atomic_json'), patch('arena.shutil.copy2'):
                result = arena.confirm()
            self.assertEqual(set(result['confirmed']), {'finished'})
            self.assertEqual(result['winner']['candidate_id'], 'good')
            self.assertEqual(arena.native.call_count, 2)

    def test_an_explicit_candidate_limit_is_still_enforced(self):
        arena = self.arena(budget=1)
        arena.submissions['agent-01']['one'] = {'mean_dps': 99.0}
        with patch('arena.canonical', return_value=({}, 'next')):
            with self.assertRaisesRegex(ValueError, 'evaluation budget exhausted'):
                arena.submit({'agent': 'agent-01', 'candidate': {}})
        result = arena.finish({'agent': 'agent-01'})
        self.assertEqual(result['state'], 'Failed')
        self.assertFalse(result['finished'])
        self.assertTrue(arena.finished.is_set())

    def test_target_health_condition_is_flagged_but_self_health_is_not(self):
        value={'currentHealthPercent':{'sourceUnit':{'type':'CurrentTarget'}}}
        candidate={'rotation':{'priorityList':[{'action':{'condition':value}}]}}
        self.assertIn('target-health condition',promotion_note(candidate))
        value['currentHealthPercent']['sourceUnit']['type']='Self'
        self.assertEqual('',promotion_note(candidate))

    def test_no_confirmed_gain_stops_without_claiming_statistical_plateau(self):
        summary = {'searches_finished':True,'winner':None,'plateau':False}
        policy = {'unconfirmed_rounds':1,'stop_on_statistical_plateau':True}
        apply_suite_stop_policy(summary,None,'arms',policy)
        self.assertEqual(summary['stop_reason'],'no_confirmed_improvement')
        self.assertFalse(summary['statistical_plateau'])
        self.assertTrue(summary['plateau'])
        self.assertEqual(summary['unconfirmed_streak'],1)

    def test_brute_force_override_can_continue_past_a_statistical_plateau(self):
        summary = {'searches_finished':True,'winner':None,'plateau':True}
        policy = {'unconfirmed_rounds':0,'stop_on_statistical_plateau':False}
        apply_suite_stop_policy(summary,None,'arms',policy)
        self.assertTrue(summary['statistical_plateau'])
        self.assertFalse(summary['plateau'])
        self.assertNotIn('stop_reason',summary)

    def test_suite_policy_allows_per_build_overrides(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);suite=root/'suite';suite.mkdir()
            (suite/'stop-policy.json').write_text(json.dumps({'default':{'unconfirmed_rounds':1,'stop_on_statistical_plateau':True},
                'builds':{'arms':{'unconfirmed_rounds':3,'stop_on_statistical_plateau':False}}}))
            with patch('search.RUNS',root):
                arms=SimpleNamespace(run=root/'suite--arms-r02',build='arms')
                rogue=SimpleNamespace(run=root/'suite--combat-r02',build='combat')
                self.assertEqual(suite_stop_policy(arms),{'unconfirmed_rounds':3,'stop_on_statistical_plateau':False})
                self.assertEqual(suite_stop_policy(rogue),{'unconfirmed_rounds':1,'stop_on_statistical_plateau':True})

    def test_legacy_coordinator_stop_marker_reuses_the_last_real_round(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);prior=root/'suite--arms-r01';prior.mkdir()
            candidate={'rotation':{'type':'TypeAPL'},'talents':'','gearIds':[]}
            for name,value in [('base-request.json',{'encounter':{'duration':300}}),('rules.json',{}),('talents.json',[]),
                               ('winner-candidate.json',candidate),('winner-request.json',{'request':'winner'})]:
                (prior/name).write_text(json.dumps(value))
            previous={'searches_finished':True,'winner':None,'plateau':False,'baseline':{'candidate_id':'x','mean_dps':100},
                      'confirmed':{'agent-01':{'familywise_upper_bound':1}},'practical_threshold_dps':0.25}
            (prior/'summary.json').write_text(json.dumps(previous))
            (prior/'manifest.json').write_text(json.dumps({'build':'arms','parent_run':None,'chain_round':1,'agents':['agent-01']}))
            args=SimpleNamespace(goal=None,continue_from=prior,build='arms',run=root/'suite--arms-r02')
            with patch('search.RUNS',root):self.assertTrue(stop_marker(args,{'unconfirmed_rounds':1,'stop_on_statistical_plateau':True}))
            marker=json.loads((args.run/'summary.json').read_text())
            self.assertTrue(marker['stop_marker'])
            self.assertEqual(marker['stop_reason'],'no_confirmed_improvement')
            self.assertFalse(marker['statistical_plateau'])
            self.assertEqual(json.loads((prior/'summary.json').read_text()),previous)
            self.assertEqual(json.loads((args.run/'winner-candidate.json').read_text()),candidate)
            self.assertEqual(json.loads((args.run/'manifest.json').read_text())['agents'],[])

    def test_task_is_about_the_goal_not_a_candidate_quota(self):
        args = SimpleNamespace(goal=None, budget=None)
        prompt = agent_prompt('feral', args, '', Path('/workspace'))
        self.assertIn('until you achieve the goal', prompt)
        self.assertNotIn('scored candidates', prompt)
        self.assertNotIn('None', prompt)

    def test_prompt_target_groups_integer_and_float_percentages(self):
        common = {'assigned': True, 'state': 'Finished', 'has_strategy_followup': False,
                  'promotion_review': '', 'holdout_gain_pct': 1.0, 'confirmed_improvement': True,
                  'selected_winner': False, 'search_gain_pct': 1.0}
        result = aggregate([{**common, 'claimed_target_pct': 6},
                            {**common, 'claimed_target_pct': 6.0}], 'claimed_target_pct')
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]['group'], '6')
        self.assertEqual(result[0]['started'], 2)
        self.assertEqual(result[0]['confirmed_improvements'], 2)

    def test_recovery_paths_are_not_performance_followups(self):
        self.assertFalse(has_performance_followup('Resume /cache/forever-dps-sweep/run after 96 evaluations.'))
        self.assertTrue(has_performance_followup('Another agent found 899.07 DPS on these seeds.'))
        self.assertTrue(has_performance_followup('The rival reportedly gained 20%.'))

    def test_prompt_outcomes_count_reported_shared_work_separately(self):
        common = {'assigned': True, 'state': 'Finished', 'has_strategy_followup': False,
                  'promotion_review': '', 'holdout_gain_pct': 1.0, 'confirmed_improvement': True,
                  'selected_winner': False, 'search_gain_pct': 1.0, 'angle':'rotation', 'angle_source':'recorded'}
        result = aggregate([{**common, 'observed_collaboration': ['Used another agent’s candidate']},
                            {**common, 'observed_collaboration': []}], 'angle')
        self.assertEqual(result[0]['with_observed_collaboration'],1)
        self.assertEqual(result[0]['confirmed_improvements'],2)

    def test_status_returns_a_compact_paginated_history(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory);workspace = root / 'agents' / 'agent-01'
            workspace.mkdir(parents=True)
            rows = {str(i): {'candidate_id': str(i), 'mean_dps': 100 + i,
                             'paired_gain': i, 'paired_standard_error': 0.1,
                             'candidate_file': f'/candidate/{i}', 'changes': [{'large': 'x' * 10000}]}
                    for i in range(15)}
            board = {'baseline_dps': 100, 'best': {'agent-01': rows['14']}, 'submissions': {'agent-01': rows}}
            (root / 'leaderboard.json').write_text(json.dumps(board))
            (root / 'manifest.json').write_text(json.dumps({'budget': None}))
            output = io.StringIO()
            with patch('sys.argv', ['sim', str(workspace), 'status']), contextlib.redirect_stdout(output):
                sim_main()
            result = json.loads(output.getvalue())
            self.assertEqual(result['evaluations_used'], 15)
            self.assertEqual([x['candidate_id'] for x in result['evaluations']], [str(i) for i in range(14, 4, -1)])
            self.assertEqual(result['best']['candidate_id'], '14')
            self.assertLess(len(output.getvalue()), 10000)
            output = io.StringIO()
            with patch('sys.argv', ['sim', str(workspace), 'status', '--offset', '10']), contextlib.redirect_stdout(output):
                sim_main()
            self.assertEqual([x['candidate_id'] for x in json.loads(output.getvalue())['evaluations']], ['4', '3', '2', '1', '0'])

if __name__ == '__main__':
    unittest.main()
