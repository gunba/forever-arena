# Tasks

## Warrior DPS round with the announced warrior tuning
- Who: the WoW sim arena conversation in Desk (Jordan's build searches).
- Goal: Jordan (12 Dec 2026): Spearing Strike now generates rage (announced for the next maintenance with Mortal Strike at 150% weapon damage); rerun the warrior sims to find the best APL. Any spec, single boss in Hyjal, 2-5 minute fights; agents on openai-codex/gpt-6.2-sol xhigh.
- State: upstream at 775eed4e42 (b23d8d1); the engine simulates the tuning (c43db89, engine/warriortuning.go; it turns itself off once upstream's spell data has it). Round warrior_fury_raid_bis-20261212-r01 started 16:31 from warrior_fury_raid_bis (1173.3 under the tuning, 1160 without) and was stopped at 17:45, 74 minutes into its 120-minute first phase, when Jordan needed the CPU for a raid (rounds cannot pause or resume). Best on its 2000 search fights, unconfirmed: agent-04 1192.4 (candidate 8bf6fbb77f75…), agent-01 1190.9 (d3bd0749cfc2…), agent-05 1190.7 (ba4acdb194d6…); evaluations/ in the run hold their requests. When Jordan frees the CPU: start r02 (launch script with a new --run), seeding the agents with these candidates, and rerun the Barrow slot ranking (tools/slot-ranking.py warrior_fury_raid_bis RUN --slots waist,legs,ranged), stopped unfinished. Then: sudden-death and winner-stage briefs, promote, sim link, APL to Gunba to hold ready (Jordan: not applied in SecretProbe until the change is live), report; tell the gold arena when CPU use ends. Main-hand ranking on the tuned engine (old rotation): Deathbringer -6.0 against Persuader, Sword of Zeal -24.4 (~/.cache/forever-arena/gear-search/warrior_fury_raid_bis.mainhand-tuned.json); raid item buffs due 14 Dec, not yet published. After the round: Elemental Sharpening Stone (18262) is obtainable again (Jordan, 12 Dec: it drops in the Barrow Deeps); take it out of REFUSED_CONSUMABLES in tools/gear-restrictions.py and regenerate.
- Files: ~/.cache/forever-arena/launch/fury-raid-bis.sh and fury-raid-bis-focus.txt; run in ~/.cache/forever-arena/runs/warrior_fury_raid_bis-20261212-r01; log ~/.cache/forever-arena/logs/fury-raid-20261212-r01.log.
- Checks: the winner is confirmed on its holdout fights before promotion; Spearing Strike's rage gain shows in the sim's resource metrics (+15 a cast).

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

## Backlog
- Who: the WoW sim arena conversation in Desk.
- Goal: smaller follow-ups from earlier requests.
- State: waiting on Jordan: go-ahead for the tank r02 order in SecretProbe (Gunba holds it); whether Swiftfeather Arrow and SAF-T Ultra Precision Scope are obtainable (refuse and refit the hunter if not); whether raid-boss deaths should weigh more than one lost fight in the tank score (r02: 3.9% against 2.7%); per-situation buffs for 5-man tank fights. To do: hunter rerun (1172.0 after the Arcane Shot hotfix); legality guards (Gnomish Battle Chicken swapped off after use, Bloodseeker with Ice Barbed Spear, Mocking Blow for DPS warriors, Natural flasks outside their zones, Elderberry Pie); Ravager fix for paladins and shamans; ForeverGear world-epic detection drift (regenerating no_epic_crafts_exalted_darkmoon_world_epics drops 55 items); rogue, Barrow, open and Feral reruns; Dark Iron Bomb zero damage, pre-pull rage decay, Dragonbreath Chili duration; rogue_subtlety_backstab's check panics on item 22005, which upstream removed.
- Files: profiles/, tools/gear-restrictions.py.
- Checks: `python3 arena/profiles.py check`.

## Profiles failing on upstream 775eed4e42
- Who: the WoW sim arena conversation in Desk.
- Goal: keep every profile runnable for its next round.
- State: 64 profiles fail `python3 arena/profiles.py check` (elixirs that do not stack, the removed judgementOfTheCrusader debuff field, consumables upstream removed such as Zul'Gurub ones, Force Reactive Disk, items now listed as unobtainable; rogue_subtlety_backstab panics on item 22005). Refit each before its next round; `tools/gear-search.py PROFILE BANK_OR_RUN --refit` replaces refused gear.
- Files: the check's output is in the update log (~/.cache/forever-arena/logs/upstream-20261212b.log).
- Checks: `python3 arena/profiles.py check`.

## Arena cache size
- Who: the WoW sim arena conversation in Desk.
- Goal: keep ~/.cache/forever-arena from filling the disk again (another agent deleted it on 28 Nov when it reached 333 GB listed).
- State: not started. Each run's evaluations/ folder holds every scored candidate; prune it once the run's winner is promoted into its profile.
- Files: ~/.cache/forever-arena/runs/.
- Checks: `du -sh ~/.cache/forever-arena` after each round.
