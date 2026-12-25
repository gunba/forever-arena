# Tasks

## Fury raid round on Opus 5.6 agents
- Who: the WoW sim arena conversation in Desk.
- Goal: Jordan (25 Dec 2026): "Can you do an Opus 5.6 arena run? We have some quota to burn for sure. Fury Warrior as usual." and "We can use more agents, to be honest. But yeah be good if the agents could find big things we missed rather than incrementally optimising".
- State: round done and promoted (warrior_fury_raid_bis: 1355.8 single target, 1402.0 on 1-10 targets on the corrected engine, against 1297.7 and 1304.9 that morning); APL and context sent to Gunba, who needs Jordan's go-ahead. Running: a last single-target gear search on the new build (unit fury-gear2-20261225, output gear-search/warrior_fury_raid_bis-20261225-winner.request.json); take over a gain only if it also holds on the run's pack bank. Then remove this section. Open: whether SecretProbe should press Oil of Immolation (Jordan's rule so far: no consumables).
- Files: ~/.cache/forever-arena/launch/fury-opus.sh, fury-opus-focus.txt, fury-opus-prompts.json, fury-opus-starts/; run ~/.cache/forever-arena/runs/warrior_fury_raid_bis-20261225-opus-r01; log ~/.cache/forever-arena/logs/fury-opus-r01.log; gear search ~/.cache/forever-arena/logs/fury-gear-20261225.log.
- Checks: no Overpower off the current target; no condition that needs the exact time to die; no single-target loss; read gains of 2% or more that the single-target guard refused.

## All-situations tank round (Protection warrior) — done, with Gunba
- Who: the WoW sim arena conversation in Desk (Jordan's build searches).
- Goal: Jordan (8 Dec 2026, via Gunba): one tank build and order for all tanking, ported as SecretProbe's whole tank order. Jordan (9 Dec): the tank does its own sundering, so the profiles carry no Expose Armor.
- State: round r02 (warrior_tank_all-20261208-r02, from the r01 winner with Expose Armor removed, db49fc0) promoted: talents 1-0505003501-250230120330001351 (two Anticipation points moved to Improved Sunder Armor), 1690.5 on the holdout fights against 1652.0, every situation up; link https://tinyurl.com/2chntqgw; sent to Gunba, who needs Jordan's go-ahead to put it live. Raid-boss deaths on 20,000 fresh fights rose to 3.9% from 2.7% (the score counts a death only as that fight's lost threat; agents tune deaths on their fixed search fights, so their own death counts overstate the gain). Remove this section once Jordan has the order in game or asks for deaths to weigh more.
- Files: profiles/warrior_tank_all.json, profiles/banks/tank_all.json; ~/.cache/forever-arena/export/gunba/tank_all_r02_*.
- Checks: per-situation threat of the profile's request against its start_request on the round's holdout seed; raid-boss deaths with arena-sim bank on the Raid boss scenario at 20,000 fights, seed 4242.

## Single-target DPS rounds: Warrior and Hunter (any spec) — done, awaiting Jordan on two hunter items
- Who: the WoW sim arena conversation in Desk (Jordan's build searches).
- Goal: Jordan (5 Dec 2026) asked for maximum single-target DPS rounds for a Warrior and a Hunter, any spec and build: talents, gear, enchants, consumables and APL all open. Rules he set: every obtainable item and the Natural flasks, but no Darkmoon Faire rewards, world-boss loot or battleground Exalted rewards; Hyjal Summit; Windshaper Skyborne; one boss with full raid buffs and debuffs; 2-5 minute fights (profiles/banks/single.json). Warrior agents run on openai-codex/gpt-6.2-sol (reasoning xhigh), Hunter agents on openai-codex/gpt-6.1-terra (max).
- State: upstream updated to 0f5a06ad8b (5b858a4), Ravager spin fix (8b661a0), both starting builds legal (f1ab131: warrior 1093.2 after a --refit gear search, hunter 1115.9). The warrior round warrior_fury_hyjal_st-20261205-r03 is done and promoted (f1ccb67: 1135.6 against 1092.7, https://tinyurl.com/23a69p24) and sent to Gunba. The hunter round hunter_hyjal_st-20261205-r02 is done: its winner used Tea with Sugar (now refused, 8d96f9f), so agent-04's tea-free build was promoted (cebc1e5: 1192.8 against 1114.9 on the holdout fights, https://tinyurl.com/2xvwymv6) and sent to Gunba. Open: Jordan to say whether Swiftfeather Arrow and SAF-T Ultra Precision Scope (crafted, schematics of no known source) count as obtainable; if not, refuse them and refit the hunter.
- Files: launch scripts and briefs in ~/.cache/forever-arena/launch/ (warrior-st.sh, hunter-st.sh); runs go to ~/.cache/forever-arena/runs/warrior_fury_hyjal_st-20261205-r03 and hunter_hyjal_st-20261205-r02.
- Checks: each profile passes `python3 arena/profiles.py check` before its round; a winner is confirmed on its holdout fights before promotion.

## Backlog
- Who: the WoW sim arena conversation in Desk.
- Goal: smaller follow-ups from earlier requests.
- State: waiting on Jordan: go-ahead for the tank r02 order in SecretProbe (Gunba holds it); whether Swiftfeather Arrow and SAF-T Ultra Precision Scope are obtainable (refuse and refit the hunter if not); whether raid-boss deaths should weigh more than one lost fight in the tank score (r02: 3.9% against 2.7%); per-situation buffs for 5-man tank fights. The 16 Dec warrior tuning is live and in upstream (engine/warriortuning.go removed). Upstream 289d6dbc63 (19 Dec: Enrage from a crit is not overwritten by a normal Enrage while 3 s or more remain; warrior spell data hotfix 115123) raised warrior_fury_raid_bis to 1308.8 from 1285.6 on its own encounter. The 19 Dec structure round's rotation (warrior_fury_raid_bis-20261219-structure-r01b) is live in SecretProbe since 19 Dec 15:27 (Gunba, on Jordan's go-ahead; packs-r01 was live before it). To do: rerank hunter_raid_bis gear on the 14 Dec raid item buffs (warrior_fury_raid_bis done 15 Dec: 1254.9 -> 1279.2); hunter rerun (1172.0 after the Arcane Shot hotfix); legality guards (Gnomish Battle Chicken swapped off after use, Bloodseeker with Ice Barbed Spear, Mocking Blow for DPS warriors, Natural flasks outside their zones, Elderberry Pie); Ravager fix for paladins and shamans; ForeverGear world-epic detection drift (regenerating no_epic_crafts_exalted_darkmoon_world_epics drops 55 items); rogue, Barrow, open and Feral reruns; Dark Iron Bomb zero damage, pre-pull rage decay, Dragonbreath Chili duration; rogue_subtlety_backstab's check panics on item 22005, which upstream removed; tank scoring gaps seen in paladin_tank_sunde (13 Dec): tank_eh's effective health counts health and armor only (no avoidance, no damage reduction such as Improved Righteous Fury), tank_eh_dtps's 300 s damage check can be met with a Greater Stoneshield Potion saved for long fights while shorter fights take about 10% more, and engine/threat.go counts guardians' threat toward the tank; the gear policy still lists Malleable Essence of Nature and Scale of Onyxia as closed materials (tools/crafter-policy.py CLOSED) though those raids opened on 9 Dec.
- Files: profiles/, tools/gear-restrictions.py.
- Checks: `python3 arena/profiles.py check`.

## Profiles failing on upstream 81ff9b7f08
- Who: the WoW sim arena conversation in Desk.
- Goal: keep every profile runnable for its next round.
- State: 62 profiles fail `python3 arena/profiles.py check` (elixirs that do not stack, the removed judgementOfTheCrusader debuff field and encounter useHealth field, consumables upstream removed such as Zul'Gurub ones and, since 16 Dec, consumable 20004 in warrior_tank_all, Force Reactive Disk, items now listed as unobtainable; rogue_subtlety_backstab panics on item 22005). Refit each before its next round; `tools/gear-search.py PROFILE BANK_OR_RUN --refit` replaces refused gear.
- Files: the check's output is in the update log (~/.cache/forever-arena/logs/upstream-20261225.log).
- Checks: `python3 arena/profiles.py check`.

## Arena cache size
- Who: the WoW sim arena conversation in Desk.
- Goal: keep ~/.cache/forever-arena from filling the disk again (another agent deleted it on 28 Nov when it reached 333 GB listed).
- State: not started. Each run's evaluations/ folder holds every scored candidate; prune it once the run's winner is promoted into its profile.
- Files: ~/.cache/forever-arena/runs/.
- Checks: `du -sh ~/.cache/forever-arena` after each round.
