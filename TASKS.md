# Tasks

## All-situations tank round (Protection warrior)
- Who: the WoW sim arena conversation in Desk (Jordan's build searches).
- Goal: Jordan (8 Dec 2026, via Gunba): "The sim should have been for all tanking situations." One tank build and order for raid bosses, raid trash, dungeon bosses, dungeon packs and single elites, which Gunba ports as SecretProbe's whole tank order (replacing the dungeon order warrior_tank_restricted r01 and the raid-boss order warrior_tank_barrow r01).
- State: bank profiles/banks/tank_all.json and profile warrior_tank_all (9674092); round warrior_tank_all-20261208-r01 runs in unit arena-tank-all from 17:58 (agents tankall_01-05 on gpt-6.2-sol xhigh, ids in its subagents.json); sudden-death and winner-stage briefs are sent by hand when arena.json's phase changes. Next: promote, sim link, apl-text, check that target changes are changeTarget NextTarget only and the death rates per situation, send to Gunba (told about 23:00), report to Jordan.
- Files: ~/.cache/forever-arena/launch/tank-all*; log ~/.cache/forever-arena/logs/arena-tank-all.log.
- Checks: per-situation threat and death rate of the winner against the start.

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
