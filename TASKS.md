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

## Profiles failing on upstream 0f5a06ad8b
- Who: the WoW sim arena conversation in Desk.
- Goal: keep every profile runnable for its next round.
- State: 57 profiles fail `python3 arena/profiles.py check` (elixirs that do not stack, the removed judgementOfTheCrusader debuff field, Force Reactive Disk, items now listed as unobtainable). Refit each before its next round; `tools/gear-search.py PROFILE BANK_OR_RUN --refit` replaces refused gear.
- Files: the check's output is in the update log (~/.cache/forever-arena/logs/upstream-20261205b.log).
- Checks: `python3 arena/profiles.py check`.

## Arena cache size
- Who: the WoW sim arena conversation in Desk.
- Goal: keep ~/.cache/forever-arena from filling the disk again (another agent deleted it on 28 Nov when it reached 333 GB listed).
- State: not started. Each run's evaluations/ folder holds every scored candidate; prune it once the run's winner is promoted into its profile.
- Files: ~/.cache/forever-arena/runs/.
- Checks: `du -sh ~/.cache/forever-arena` after each round.
