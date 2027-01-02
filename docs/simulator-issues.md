# Simulator issues for search agents

The arena runs the official WoWSims Forever simulator unmodified. These are the behaviours a search must not
rely on. Agents add suspected issues with `./sim report`; `arena/collect_reports.py` gathers them, and a
confirmed one is added here (and reported upstream if it is a simulator bug).

## Rotations

- A rotation action whose spell the character does not know, such as a racial of another race or a talent
  that is not taken, never fires. The simulator warns ("does not know spell ..."); the arena rejects a
  candidate that adds warnings the starting build did not have.
- A condition that cannot be resolved (an aura that never exists for this build) is dropped from its
  `and`/`or`, which can make the guarded action unconditional. The simulator warns about it.
- A math operation on a true/false value, such as `not(...)` times a duration, is dropped from the value that
  holds it: `max(next_swing, not(...) * 8s)` is just `next_swing`. Upstream records that warning only on values
  with a UUID, which hand-written rotations lack, so the engine gives every value one before reading warnings
  (`engine/aplwarnings.go`). The 19 Dec structure round's winner had six such terms; the profile has them
  removed, with identical results.
- The remaining time (`remainingTime`, and `currentTime` plus it) is exact in the simulator. In the game the player
  and SecretProbe only estimate it, so a condition that needs the time to die to within a few tenths of a second does
  not carry over: the 19 Dec raid winner's single-target "last Execute can wait" hold, which held swings until about
  0.1 s before death, ended with the target dead and no Execute in 73 of 101 holds in game. Gains that rest on such
  timing are not taken up.
- A Move line anywhere in the priority list, even one that can never fire, makes the simulator check the whole list every
  reaction time during the global cooldown; without one it checks there only when rage changes or a swing lands
  (`looksThroughGCD` and `hasMove` in `sim/core/apl.go`). That alone gains 3 to 5 DPS for a rotation with many narrow
  windows (2 January 2027: the Fury raid profile) and nothing for one without them, so an identity with `playable` refuses it.
  Checking every 50 to 200 ms instead changes playable rotations by under 4 DPS. Reported by agents 05, 07 and 10 of
  warrior-one-20270102-r01.
- In a fixed-duration fight a target-health condition can resolve to a constant. Use the remaining-time or
  execute-phase values instead; candidates that test the target's health are not promoted.
- A cast action can name a spell the character knows but a rotation may not cast: the simulator's spell lookup
  falls back to such spells so that values can read them, and the cast then fires them directly. Heroic Strike's own
  strike ({11567}, tag 0) cast outright skips the next-swing queue (tag 1) and adds an attack the game never makes.
  The legality check refuses casts of spells the simulator does not mark castable, as the web sim's menus do.
- A pre-pull Prowl cast in the last second before the pull lets a cat's first auto attacks land early: the score
  rises from -1 s (equal to -21 s) to -0.01 s, by up to about 10 DPS, worth up to one extra auto attack a fight.
  The legality check refuses a pre-pull Prowl later than -1 s (`LateProwlProblems`, `engine/rotation.go`).
  Reported by agent-02 of feral_nopvp-20261118-r04.
- A pre-pull action's condition is read when the action's time comes, and the action is skipped if it is false
  (upstream since 540b98cbfa); for example `currentRage` there is the fight's starting rage plus what earlier
  pre-pull actions gave.
- A warrior can Charge while Bloodrage runs. Its Classic tooltip says it keeps him in combat, and until 2 Jan 2027 the
  engine refused Charge for its 10 s, but in Forever raid logs 39 Charges by warriors without Vanguard came 1 to 10 s after
  Bloodrage with its buff still ticking, 7 of them as the first action in 15 s. Charge is never made in the middle of a raid
  boss's fight. A rotation that opened with Bloodrage and Charge never reached its target and scored nothing (upstream's Arms
  preset did), so scores and conclusions about Charge openers and Arms from rounds before that date are too low. Rage does not
  decay while Bloodrage runs.
- A set swapped in before the pull stays on into the fight until an Item Swap: Main runs (upstream 7887c00070); armor never
  changes in combat. Its weapons swing at their own damage and speed since upstream d198aa7e88.
- A swap set that lists an off hand but leaves the main hand empty unequips the main hand when it swaps: upstream's
  `enableItemSwap` swaps the main-hand slot along with the off hand. The warrior then swings unarmed, Heroic Strike
  never fires and the main hand's procs stop, about half the damage. The legality check refuses such a set; name the
  main hand in it too, the worn one to keep it. Reported by agent-05 and agent-07 of
  warrior_fury_restricted-20261115-r03.
- The warrior option `hasBsT2` adds Battlegear of Wrath's 3-piece bonus to the warrior's own Battle Shout whether
  or not the set is worn; the legality check refuses it without three pieces (the set is not in the game files).
- Two pre-pull actions that reference the same group fail with "Group reference not found" and do nothing; put
  the group's actions in the pre-pull list directly, each with its own condition.
- `autocastOtherCooldowns` as a pre-pull action crashes the simulator when the build has external cooldowns
  such as Power Infusion (`APLActionAutocastOtherCooldowns.Execute`, a nil major cooldown). Use it in the
  priority list only.
- Hostile effects must not land before the pull, except Hunter's Mark. Candidates whose first fight shows
  hostile damage before time zero are not promoted.
- Rage does not decay out of combat in the simulator, so rage gained long before the pull is all kept at the
  pull. Candidates whose first fight gains rage more than 10 seconds before the pull are not promoted;
  Bloodrage keeps a warrior in combat for its 10 seconds, so a pre-pull Bloodrage at -10 s or later is real.
- Rend rank 7, the rank a level-60 warrior casts, carries rank 2's measured attack power share (0.02 a tick)
  unmeasured (`sim/warrior/rend.go`; ranks 2 to 6 are measured in upstream EV-0019, EV-0048 and EV-0203). A rotation
  whose gain rests on spreading Rend is checked with Rend's damage in mind. Thunder Clap's share is measured at
  every rank since EV-0203. Reported by agents 03 and 05 of warrior_fury_raid_bis-20261216-packs-r01.
- Upstream opens Overpower's window as one aura on the warrior (`registerOverpower`), so on packs a dodge by one
  target lets Overpower be cast on another. The game gives a combo point on the enemy that dodged (spell 1282733)
  and players report Overpower usable only on that enemy, so the engine allows Overpower only on the last enemy
  that dodged (`engine/overpowertarget.go`). On the 16 Dec packs bank this costs the Fury raid rotation 0.5-1% on
  2-10 targets and nothing on one. Reported by agents 01 and 07 of warrior_fury_raid_bis-20261216-packs-r01. Checked on 138
  raid parses of 29 Dec 2026 to 2 Jan 2027: with several enemies near, all 35 Overpowers of warriors without Bloodthrill went
  to the last enemy that dodged, and 190 of 191 with it to one that had dodged or been struck under Rend.
- Bloodthrill opens Overpower's window on the enemy its main-hand swing, Heroic Strike or Cleave hit. Until 25 Dec 2026
  the engine recorded only the last enemy that dodged, so on packs it refused Bloodthrill's Overpowers; scores of
  Bloodthrill builds from rounds before that date are too low on packs. Reported by agents 05, 06, 07, 09, 10 and 12 of
  warrior_fury_raid_bis-20261225-opus-r01.
- A dual wielder's Whirlwind uses Sweeping Strikes with both hands in the game: besides the main hand's one strike, each of its
  off-hand strikes, landed or not, brings an off-hand strike (462890) and uses a charge, so one Whirlwind among four enemies
  uses all five. Upstream leaves the off-hand strikes out (EV-0216); the engine adds them since 2 Jan 2027
  (`engine/sweepingstrikes.go`, with the measurements). It costs the dual-wield Sweeping Strikes builds of that day 0.1%, as
  they use the charges before they turn to Whirlwind. In raid logs of 29 Dec 2026 to 2 Jan 2027 swings, Cleave (a copy for
  each of its two strikes), Mortal Strike, Overpower, Spearing Strike, Slam, Hamstring and Windfury's attacks are all copied,
  as upstream has it. None of 35,723 ranked parses of those raids gives up both Mortal Strike and Bloodthirst.
- Sweeping Strikes copies a hit at its own size. Upstream marks the copy as a hit of either hand, so Dual Wield Specialization's
  bonus for the off hand raises every copy by 25% at 5 points. In a raid log of a warrior with 4 points and a weapon in each
  hand, 79 copies were 1.02 times their hits before armor, where upstream would give 1.20. The engine corrects it since
  2 Jan 2027 (`engine/sweepingstrikes.go`). It took 0.8 to 1.3% from dual-wield Sweeping Strikes builds, which had led every
  other design on packs in warrior-packs-20270102-r01, a round that was stopped for it. Reported by agent-02 of that round.
- Sweeping Strikes' copy goes to the next enemy in the simulator's order, so a rotation that changes target while the charges
  last can send the copies to the enemy with the raid's debuffs. In the game it goes to whichever enemy is near. Such a
  rotation is not promoted. Reported by agent-01 of warrior-packs-20270102-r01.
- Enemies without the raid's armor debuffs (a bank's `bare_adds`) take a warrior's own Sunder Armor since 2 Jan 2027
  (`engine/bareenemy.go`); before, they had the debuffs and more armor, and his stacks were refused. In the simulator five
  Sunders on the second enemy and one every 26 s gain about 3% on packs, because every enemy lives for the whole fight. In his
  boss fights of 23 to 30 December 2026 they would have paid on 6 of 274 second enemies, for 0.3% of his damage; only Ravus and
  Darlissa, two bosses who live for the whole fight, were worth it (7%). So raid profiles refuse Sunder Armor, and the advice
  is given by boss. Reported by all agents of warrior-packs-20270102-r01.
- On a bank of fixed target counts every enemy lives for the whole fight, which makes spreading Rend, own Sunder Armor and
  trips to Battle Stance for them look better than they are in a raid. A bank of `replays` (`profiles/banks/raid_replays.json`)
  has enemies that come and die as logged. There Rend on the others gains 10 to 33 DPS where a second boss lives on (Council of
  Thorns, Old Gloomlurker, Ravus and Darlissa) and costs 2 to 9 where adds die within seconds (Elder Minderel, Time-Lost
  Battalion), and an APL cannot tell the two apart.
- Enrage starts only from damage an enemy deals: in 360 raid reports none of 26 Goblin Sapper Charge crits on their own
  user started it, against 1,127 of 1,145 crits from enemies. Upstream follows this since 37d7e383f3 (28 Dec 2026), and
  the arena's engine since 25 Dec 2026. Before that, Enrage's points looked worth 5 to 10 DPS to a DPS warrior whom
  nothing hits. The simulated warrior still takes no damage, so now the points look worth nothing: in Hyjal Summit raids
  of 23 to 30 Dec 2026 Enrage was up 8 to 21% of a Fury warrior's time on target, about 2 DPS a point. Add that by hand
  before moving points out of Enrage (3/5 with 2/2 Improved Bloodrage, the searches' choice, gains 2 to 5 DPS in the
  simulator and is no better in a raid).
- Enemies avoid nothing while they cast: in the 30 Dec 2026 Hyjal Summit log, 1,017 melee attacks on casting bosses met no
  dodge or parry. Upstream's targets never cast, so they dodge 6.5% of a warrior's attacks (less his expertise) for the
  whole fight, against 5.0% measured over 75,273 attacks on raid bosses, and a warrior gets about a quarter more
  Overpowers than in game. Since 30 Dec 2026 the engine takes a raid boss's dodges away for 28% of the fight
  (`engine/bosscasting.go`) for warriors, rogues and feral cats. Retribution paladins, enhancement shamans, hunters in
  melee and pets still meet the full rate, and tanks still meet a boss's full parries and blocks. Upstream's own rule
  (d9e6ce90fd, enemies avoid nothing during a hardcast) acts only on targets that cast, which the standard raid target does
  not. Checked on 138 raid parses of 29 Dec 2026 to 2 Jan 2027: bosses dodged 3.7% of 26,797 attacks, and 3.8 to 4.1% in
  the simulator with the same gear.
- An off-hand white crit gives 1.67 times a plain off-hand hit's rage to a warrior with 5 points in Dual Wield
  Specialization, not twice: the crit does not double the talent's share. Upstream doubles it all (EV-0053, measured
  without the talent); the engine corrects it since 30 Dec 2026 (`engine/offhandrage.go`, with the measurements).
  Checked on 69 Fury parses: the talent's share comes just after the swing and is as large on a crit (Flurry Axe 1.3) as on
  a hit (1.4). Together the two corrections move the raid Fury build by under 1%: fewer Overpowers, but more of everything
  else lands.
- Played by their own rotations in the same raids, Arms warriors do 91% of the damage of Fury warriors (35,723 parses up to
  2 Jan 2027), while the simulator rates the gear and talents of both as equal with upstream's rotations. Per cast the two
  agree (Mortal Strike, Slam, Overpower, Heroic Strike and Windfury within 2%; swing rage 4.50 per second of a two-hander's
  speed and 3.46 of a main hand's; Bloodthrill 21% against 20%), and real Arms players let Mortal Strike wait 1.8 s on
  average with the rage for it in hand. So the difference is play, and an Arms build's simulated score can be reached.
- Oil of Immolation (8956) restarts the swing timer in the game too (upstream EV-0334, 2,993 of the 3,557 uses it
  measured). Used just after a main-hand swing it costs the main hand nothing and moves an off-hand swing that has more
  than half its time left forward. A player presses it by hand, so its rule must still gain when pressed late.
- The APL value Spell Expected DPET reads zero for the Fury warrior's Bloodthirst, Whirlwind, Rend and Cleave,
  which register no expected-damage callback; rotations cannot rank those spells by it. Reported by agent-06 of
  warrior_fury_raid_bis-20261216-packs-r01.
- Taunt and Challenging Shout only roll their hit: they set no target and force no attacks
  (`sim/warrior/taunt.go`, `challenging_shout.go`). Reported by agent-03 of warrior_fury_raid_bis-20261216-packs-r01.
- Overlapping ranks of the same damage-over-time spell (Corruption, Frostfire Bolt) are not promoted: the
  game's rule for them is unverified.

`upstream/.github/skills/wowsims-apl/SKILL.md` explains preset lines, timing, values and why a cast never
fires; `upstream/tools/APL.md` lists the actions and values.
- Concussion Blow only rolls its hit: it applies no stun (upstream `registerConcussionBlow` in
  `sim/warrior/talents_protection.go` calls `CalcAndDealOutcome` and nothing else), so the swings a stunned mob
  would lose never reach the fight, and its mitigation cannot be measured. Reported by agent-01 of
  warrior_levelling_prot_2h-20261105-r01.
- Disarm only tracks its debuff: the core has no disarm effect (`sim/warrior/disarm.go` says so), so a disarmed
  mob hits as hard as before and Disarm's mitigation cannot be measured. Reported by agents 01 and 02 of
  warrior_levelling_prot_2h-20261105-r01.
- No target ever dies, so Victorious never comes and Victory Rush is never cast (`sim/warrior/victory_rush.go`:
  "the Sim never kills a target"). In levelling, where every pull ends in kills, its value cannot be measured.
  Reported by agent-08 of warrior_levelling_prot_battle-20261105-r01.
- The feral specs register only feral spells (`RegisterFeralSpells` in `sim/druid/druid.go`), so a cat or bear cannot
  leave form to cast Hurricane, Moonfire, Wrath or Starfire, which every druid learns; the rotation warns that it does
  not know them. Whether a feral gains by shifting out to Hurricane on large packs cannot be measured. Reported by
  agents 03, 06, 07, 08, 09 and 10 of feral-20261114-r01.
- Berserker Rage doubles the rage from damage taken while it lasts (`berserkerRageDamageTakenRageMultiplier = 2.0`
  in `sim/warrior/berserker_rage.go`), a value upstream marks as untested in game: the game files give no amount.
  Reported by agent-02 of warrior_levelling_prot_2h-20261105-r01.
- Mutilate's cast is itself a landed main-hand special hit (`registerMutilate`, `sim/rogue/talents_assassination.go`)
  as well as triggering its two strikes, so each Mutilate rolls every main-hand proc twice: poisons, Crusader and
  weapon procs. Upstream marks this unverified in the game (its TODO asks whether the cast procs main-hand poisons
  itself). With the cast dealing no landed outcome of its own, the leading Mutilate builds of
  rogue_hyjal_st-20261120-r01 scored about 31 DPS lower (924.6 to 893.6 on 5,000 single-target fights) and the
  Combat build no differently. Until the game's behaviour is known, judge a Mutilate build's lead over other specs
  without that 31. Reported by agent-04 and agent-05 of that round.
- The Natural flasks (274273-274276) give their combat effects only when the encounter's `zoneId` is Mount Hyjal
  (616), Hyjal Summit (16597) or the Barrow Deeps (16871); `areaTypes` alone leave them inert. Profiles that fight
  in a raid carry its zone id. Reported by the agents of warrior_fury_raid_bis-20261212-r02.
- A paladin's judgements stay on every enemy he judges: the game allows one Judgement per paladin at a time, but the
  simulator keeps one aura array per judgement (`newJudgementAuras` in `sim/paladin/seals.go`) and judging a new
  enemy, or judging another seal, does not remove the earlier one. A rotation that spreads Judgement of the
  Crusader (or keeps two kinds up) gets bonuses the game would not give; builds must judge one enemy with one
  judgement. Reported by agent-01 and agent-04 of paladin_tank_sunde-20261213-r01.

## Gear and buffs

- Upstream's database follows the live game's item cache, so an item the live files do not hold yet is
  missing altogether, and it stamps every item phase 1. Obtainability is therefore the arena's own rule
  (`profiles/gear-policy.json`): classic raids that are not open are excluded, classic items above item level
  66 and new items above 71 are excluded, and so are legendaries. Rewards of content opening after launch,
  placeholder items and the other faction's honor-rank gear and battleground reputation rewards are listed
  from ForeverGear's data (`tools/forevergear-policy.py`). An item with no known source is allowed: Forever has
  not launched, and many of its items have no source recorded yet.
- Ravager's spin (9632) is meant to stop the wearer's auto attacks for its 9 s, but upstream only moves the next
  swing to the spin's end (`PauseMeleeBy`), and a haste gain during the spin (Flurry) shortens what is left of that wait,
  so white swings and the Cleaves and Heroic Strikes queued on them land before the spin ends.
  On 10-mob Cathedral pulls this was about 6% of a Ravager build's damage; on one target about 0.4%. The engine
  stops warriors' and hunters' swings for the whole spin (`engine/ravager.go`); other classes that can wield it
  are not covered yet.
- Stratholme Holy Water (13180) and Anthion's Holy Water (22151) damage only Undead in the game, but upstream
  registers them as ordinary explosives that hit any target, including the arena's mechanical boss. The policy
  denies both (`deny_consumables`).
- Crystal Charge (11566) misses every raid boss on purpose: its whole spell counts as a stun, which a level 63 target is
  immune to, so upstream lets none of its damage land. It works on lower targets.
- A mage gets one of each conjured mana gem a fight from the class (`registerManaGems`). Picking a gem as the
  conjured consumable as well registers a second, reusable copy on the same cooldown, about three Mana Rubies a
  fight instead of one ruby, one citrine and part of a jade, so the policy denies the gems as consumables.
- Upstream's leftover database carries the placeholder Greater and Legendary Arcane Amalgamation leg and head
  enchants (1523–1530, 1532, 1543), named [PH] in the game's data. The policy denies them (`deny_enchants`).
- A pre-pull item swap only lasts into the fight when the rotation's last pre-pull `itemSwap` action is to the
  main set. Otherwise upstream swaps back to the main set itself at -1 s (`APLRotation` in `sim/core/apl.go`),
  so a set swapped to before the pull, such as Manual Crowd Pummeler's, is off again when the fight starts. A
  final pre-pull swap to the main set whose condition is false (`not activeItemSwapSet Swap1`), as in
  upstream's Feral rotation, keeps the swap set on.
- ForeverGear counts crafted items as obtainable whatever their materials and however they bind, and upstream
  records neither. `tools/crafter-policy.py` reads both from Wowhead's Forever tooltips: items whose every
  recipe needs a closed raid's material (Molten Core's cores, Zul'Gurub's Bloodvine, Naxxramas's Frozen Runes)
  are refused, and items that bind when picked up need their profession. ForeverGear has no faction for quest
  rewards either (Rune of the Guard Captain is Horde-only); `tools/forevergear-policy.py` lists those found.
- The arena does not limit raid buffs, party buffs, individual buffs or debuffs beyond legendary-only effects
  the raid's Battle Shout, which is at most 1 (the trainer's rank 6), and Power Infusion, which a raid's
  priests give to its spellcasters: at most 1 for a mage, warlock, shadow or smite priest, balance druid or
  elemental shaman, and 0 for any other spec; Mana Tide Totem, at most 1 as one reaches a party; and
  Innervate, at most 1. The simulator decides what stacks.
- Spell ranks taught by books from the Ruins of Ahn'Qiraj (Heroic Strike 9, Battle Shout 7, Revenge 6, Shadow
  Bolt 10, Immolate 8, Corruption 7, Frostbolt 11, Fireball 12, Arcane Missiles 8, Starfire 7, Healing Touch 11,
  Rejuvenation 11, Serpent Sting 9, Aspect of the Hawk 7, Backstab 9, Feint 5, Deadly Poison V, Blessing of Might 7,
  Blessing of Wisdom 6, Holy Light 9, Greater Heal 5, Renew 10, Prayer of Healing 5, Healing Wave 10, Grace of Air
  Totem 3, Strength of Earth Totem 5) are refused when a fight casts them (`deny_spells` in the gear policy), and a
  round's starting build has them moved to the trainer's rank.
  Upstream registers a trainer rank beside only these; other spells and raid buffs still use their highest
  rank, which may be a book rank nobody can learn yet.
- Goblin Sapper Charge (10646) crashes a mage with Ignite: the charge's damage to its user is a fire spell hit the
  mage deals itself (`registerCasterDamageSpell` in `sim/common/shared/consumable_explosives.go`), and when it
  crits, Ignite's trigger asks for an Ignite on the mage, which has none (`talents_fire.go`, a nil `Dot`). The
  fight fails rather than scoring; use another explosive. Reported by agent-03 and agent-08 of
  mage_restricted-20261115-r01.
- The Flasks of Natural Accuracy, Aggression, Precision and Swiftness (274273-274276) give their hit, crit,
  expertise or haste only in Mount Hyjal, Hyjal Summit and the Barrow Deeps, and only Stamina anywhere else, but
  upstream (`consumables_natural_flasks.go`) takes every fight to be there. The arena's fights are dungeons and
  world bosses, so the gear policy refuses them (`deny_consumables`). Reported by agent-01 and agent-10 of
  rogue_restricted-20261115-r01.
- Diamond Flask (20130) registers only its heal on use; its Forever Strength effect (1318073) is not simulated
  (`stat_bonus_procs_auto_gen.go`), so the trinket scores below what it gives. Reported by agent-10 of
  warrior_fury_restricted-20261115-r01.
- Flamebreak Talisman (280071) gives +33 Agility on use, and another +33 only near an elemental, but upstream
  (`NewSimpleStatActive` in `sim/common/forever/stat_bonus_cds_auto_gen.go`) applies both effects whatever the
  target, +66 against the arena's mechanical boss. Do not rely on it.
- Some set bonuses are not simulated. Soulforge
  Armor's 4-piece Crusader's Wrath proc is simulated since upstream b9128968a0, at about one proc a minute on
  swings and casts, a rate fitted to logs and not yet validated (upstream EV-0144). Still missing: Battlegear of
  Heroism's 3- and 5-piece bonuses (health over time, a disarm removed when struck), which have no place in a boss
  fight.
- A weapon proc's chance per hit is fixed from the main hand's swing speed when its proc manager is built (at
  the start and on each weapon swap, `newDynamicWeaponProcManager` in `sim/core/procs.go`), and a druid's form
  change (`SetMH` in `sim/druid/forms.go`) does not rebuild it. The same weapon then procs at the cat paw's rate
  (1.0 s) or the bear paw's (2.5 s) depending on whether it was equipped before or after shifting: Flame Wrath's
  fire ring gave about 420 DPS on 10 targets when carried from cat into bear and about 830 when equipped in bear.
  A build must price each form's procs on that form's paw (equip the weapon in the form that fights with it) and
  must not carry a bear-priced chance into cat, which would give 2.5 times the cat rate. Reported by agent-03 and
  agent-04 of feral_nopvp-20261119-r05.
- Upstream's item data can lag the live game's hotfixes. The engine applies the ones listed in
  `engine/hotfixes.json` to its own item data, so searches and checks use the live stats, but an exported link
  shows upstream's stats on the web sim until upstream has the change. The list is empty: upstream's items
  update of 18 November (1.60.1.70959) carries the one hotfix it held, the Soulforge tank pieces' change from
  Strength to Intellect and spell power.
