# Tasks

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
- Note: Elemental Sharpening Stone is refused since 5 Dec (Jordan: it does not exist in Forever); both builds switched imbues (warrior Dense Weightstone 1133.2, hunter Shadow Oil 1190.3, on the holdout fights). Other profiles that use it fail the check until refitted.

## Fury raid best in slot (raid loot from Wowhead)
- Who: the WoW sim arena conversation in Desk (Jordan's build searches).
- Goal: Jordan (10 Dec 2026): raid best in slot for Fury Warrior DPS with the new raids' loot as Wowhead gets it, including The Watchers' ring at Exalted (Warden's Signet).
- State: upstream's database has none of the new raid loot, so tools/wowhead-items.py turns Wowhead's records into engine/items/wowhead.json (359 items after the 10 Dec 12:20 refresh, 50 with effects not modelled; Wowhead lists no drop sources yet), which the engine embeds and build/db.json merges. Profile warrior_fury_raid_bis (allow_items admits the item level 75 drops and Onyxia's head quest rewards, allow_restrictions watchers). First gear search 1135.2 -> 1196.0 (d0f592d). Jordan wants the gear list only, not an arena round: round r02 was stopped. Second gear search with the refreshed items runs as unit gear-raid-bis-2 (log ~/.cache/forever-arena/logs/gear-raid-bis-2.log). Next: set its result as the profile request, compare Warden's Signet of Ferocity in each ring slot, report the gear with the DPS each item adds; then remove this section.
- Files: tools/wowhead-items.py, engine/extraitems.go, engine/items/wowhead.json, .pi/tools/wowhead_items.js (refresh from Wowhead in Chrome, then commit wowhead.json), profiles/warrior_fury_raid_bis.json; raw Wowhead records in ~/.cache/forever-arena/wowhead/.
- Checks: build/arena-sim sims a build wearing a new item (Helm of Glory 280904); the profile's catalog lists the new items; rerun the refresh before a later round, since Wowhead gains items daily and upstream may add them (upstream's record then wins).

## Backlog
- Who: the WoW sim arena conversation in Desk.
- Goal: smaller follow-ups from earlier requests.
- State: waiting on Jordan: go-ahead for the tank r02 order in SecretProbe (Gunba holds it); whether Swiftfeather Arrow and SAF-T Ultra Precision Scope are obtainable (refuse and refit the hunter if not); whether raid-boss deaths should weigh more than one lost fight in the tank score (r02: 3.9% against 2.7%); per-situation buffs for 5-man tank fights. To do: hunter rerun (1172.0 after the Arcane Shot hotfix); legality guards (Gnomish Battle Chicken swapped off after use, Bloodseeker with Ice Barbed Spear, Mocking Blow for DPS warriors, Natural flasks outside their zones, Elderberry Pie); Ravager fix for paladins and shamans; ForeverGear world-epic detection drift (regenerating no_epic_crafts_exalted_darkmoon_world_epics drops 55 items); rogue, Barrow, open and Feral reruns; Dark Iron Bomb zero damage, pre-pull rage decay, Dragonbreath Chili duration; rogue_subtlety_backstab's check panics on item 22005, which upstream removed.
- Files: profiles/, tools/gear-restrictions.py.
- Checks: `python3 arena/profiles.py check`.

## Profiles failing on upstream 32522a2dbc
- Who: the WoW sim arena conversation in Desk.
- Goal: keep every profile runnable for its next round.
- State: 61 profiles fail `python3 arena/profiles.py check` (elixirs that do not stack, the removed judgementOfTheCrusader debuff field, Force Reactive Disk, items now listed as unobtainable). Refit each before its next round; `tools/gear-search.py PROFILE BANK_OR_RUN --refit` replaces refused gear.
- Files: the check's output is in the update log (~/.cache/forever-arena/logs/upstream-20261210.log).
- Checks: `python3 arena/profiles.py check`.

## Arena cache size
- Who: the WoW sim arena conversation in Desk.
- Goal: keep ~/.cache/forever-arena from filling the disk again (another agent deleted it on 28 Nov when it reached 333 GB listed).
- State: not started. Each run's evaluations/ folder holds every scored candidate; prune it once the run's winner is promoted into its profile.
- Files: ~/.cache/forever-arena/runs/.
- Checks: `du -sh ~/.cache/forever-arena` after each round.
