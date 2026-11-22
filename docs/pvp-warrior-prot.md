# Protection/Arms PvP rotation (17/3/31)

The rotation Jordan's level-60 Horde warrior plays in PvP with a shield, for SecretProbe's one-button PvP
profile. It has two layers: a melee core measured in the simulator, and rules above it for what the simulator
cannot play out (casters, kiting, fear, dispels). The core is the arena's winner; the rules are written from
the game's mechanics and are not measured.

## Build

- Talents `05303013002-03-055033120000201351`, read from Jordan's screenshot of 22 Nov 2026:
  - Arms 17: Deflection 5, Improved Rend 3, Improved Tactical Mastery 3, Anger Management, Deep Wounds 3, Impale 2.
  - Fury 3: Cruelty 3.
  - Protection 31: Shield Specialization 5, Iron Will 5, Improved Revenge 3, Improved Thunder Clap 3, Last Stand,
    Master of Defense 2, Improved Shield Bash 2, Concussion Blow, Focused Rage 3, Bastion 5, Shield Slam.
- Gear: the restricted tank set (profiles/warrior_tank_restricted.json), Horde Windshaper Skyborne, one-hander and
  shield, with the unobtainable Wild Leather Armor Kits replaced. It stands in for Jordan's PvP gear, which the
  arena does not have; the rotation needs a shield (Shield Slam, Shield Block, Bastion's 10%).
- Pressed by Jordan, never by the rotation: Recklessness, Retaliation, Shield Wall, Last Stand, Bloodrage,
  Disarm, Concussion Blow, Intimidating Shout, trinkets, potions, explosives and target changes.
- Never used: Sunder Armor. It works on players, but in real PvP it takes too long to stack and falls off when
  targets kite (Jordan, 22 Nov). In the duel model it was worth about 13% on fights of 40 s or more and nothing
  under 20 s on one target.

## Layer 1: the melee core (measured)

- Profile `profiles/warrior_pvp_prot.json`, arena round `warrior_pvp_prot-20261122-r02` (winner request:
  `~/.cache/forever-arena/runs/warrior_pvp_prot-20261122-r02/winner-request.json`), forever-arena 3230a96, upstream
  a73af71451. WoWSims link: https://tinyurl.com/24pfr72b
- The opponent is a stand-in for a geared level-60 physical melee player (a two-handed warrior or a rogue): level
  60 humanoid, 3000 armor, swinging every 3.3 s for about 1,480 to 2,080 before armor (base 1,200 to 1,800 plus its
  1,200 attack power), its white swings and abilities folded into one swing, no crushing blows. It does not move,
  kite, cast, stun or fear, and nobody heals either side. Fights last 30 to 120 s.
- Score: exchange, the warrior's damage per second over the damage it takes per second, times 1000, fight by
  fight (`metric: exchange` in engine/bank.go): which of two players with like health dies first in a trade of
  blows. Bank `profiles/banks/pvp_duel.json`.
- Result: 2,592 exchange on 5,000 independent fights, against 2,527 for the round's start (round 1's best with its
  Sunder lines removed). About 307 damage per second dealt and 124 taken.

What the core does, in priority order (18 entries; the APL is the reference):

1. Opener: Rend in the first 3.25 s at 10 rage or less, then Thunder Clap if the target has none in the first 12 s.
2. Battle Shout when it has 3 s or less left.
3. Shield Block when it is about to run out, with more than 5.6 s of fight left, Revenge nearly ready and enough
   rage (23+, or less when Revenge's window is short).
4. Revenge whenever usable.
5. Rend refresh in Defensive Stance at 33 to 53 rage with 2.8 s or less left on it, outside the execute phase.
6. A short Berserker Stance window for Shield Slam (3% more crit) at 17 to 37 rage when Shield Slam and the global
   cooldown are both ready and Revenge's window still has time, then Shield Slam. Shield Slam has a wait: hold up to
   0.3 s (plus up to 0.22 s while in Berserker Stance) for it.
7. Shield Slam whenever usable.
8. Thunder Clap when its slow has 8 s or less left and the fight lasts past its end.
9. Execute phase (target under 20%): Berserker or Battle Stance at 12+ rage, Execute, and back to Defensive Stance
   when rage drops under 12 between swings.
10. Back to Defensive Stance whenever not in it outside the execute phase.
11. Demoralizing Shout when it has 15 s or less left and the fight lasts past its end.
12. Rend when it has 4 s or less left, timed not to clip an imminent tick, and the fight lasts 8 s past it.
13. Thunder Clap early refresh (24 s or less left) when rage is high (44+, or 28+ with Shield Slam and Revenge not
    about to be ready).
14. Heroic Strike at 41+ rage.

What each part is worth on the stand-in (10,000 fights, the part removed from the winner):

| Removed | Exchange | Damage dealt | Damage taken |
|---|---|---|---|
| Thunder Clap | -14.8% | +2.5% | +19.5% |
| Shield Block | -10.2% | -5.5% | +5.7% |
| Execute | -7.1% | -8.0% | -0.8% |
| Rend | -4.9% | -5.1% | -0.3% |
| Demoralizing Shout | -4.2% | +1.3% | +5.7% |
| Berserker Stance Shield Slam windows | -1.0% | -1.2% | -0.3% |
| Heroic Strike | -1.0% | -1.4% | -0.3% |

Notes:
- Thunder Clap's value is its 20% slow on the attacker's swings; its damage share from attack power (0.07) is
  measured in game for one rank only (docs/simulator-issues.md). Agents found the winner still ahead with that share
  removed.
- Berserker Stance raises damage taken by 10% while it is up; the windows are short and pay about 1%, so they are the
  first thing to leave out if they play badly in game.
- The simulator does not model Disarm or Concussion Blow on the stand-in (neither lowers the damage taken), nor
  kiting, healing or crowd control.

## Layer 2: rules above the core (not measured)

These come first when they apply; otherwise the core plays. Each names the state SecretProbe needs.

1. **Interrupt.** The target is casting or channelling an interruptible spell within melee range: Shield Bash
   (Battle or Defensive Stance, 12 s cooldown; Improved Shield Bash also silences 3 s). If Shield Bash is cooling
   down and the cast is a heal, Polymorph, Fear, Mind Control or Mana Burn, switch to Berserker Stance and Pummel
   (10 s cooldown); the core's stance line brings it back to Defensive. Needs: the target's cast or channel, its
   spell and whether it can be interrupted, melee range.
2. **Fear.** The target is a warlock casting Fear or Howl of Terror and Shield Bash is cooling down: Berserker
   Stance and Berserker Rage (30 s cooldown; 10 s immunity to fear and incapacitates). Needs: the target's class and
   cast.
3. **Dispel.** The target is a player with a dispellable magic buff worth removing (Power Word: Shield, Ice Barrier,
   Blessing of Freedom, Arcane Power, Presence of Mind, Power Infusion, Inner Focus, Divine Favor, Nature's
   Swiftness, Innervate, Barkskin, Fear Ward): Shield Slam as soon as it is ready, ahead of Revenge. It has a 50%
   chance to remove one magic effect. Needs: the target's buffs with their dispel type.
4. **Snare.** The target is a player, is moving, and has no snare or root on it: Battle Stance and Hamstring (15 s,
   50% slow), then back to Defensive Stance. Below 30% health, Hamstring anything that can run. Against a melee
   player who stands and fights, stay in Defensive Stance (the measured core). Needs: the target's speed, its snares
   and roots.
5. **Casters.** Against a mage, warlock, priest or a druid in caster form, leave out Thunder Clap, Demoralizing
   Shout and Shield Block: they only weaken melee and ranged physical attacks, so they are wasted rage, and
   Revenge will rarely be up. Spend the rage on Shield Slam, Rend, Heroic Strike and rules 1 to 4. Thunder Clap
   stays useful on melee pets and when two or more melee attackers are within 8 yards (it hits up to 4). Needs: the
   target's class and druid form.
6. **Stealth.** Against a rogue or a druid, keep Rend up whatever the core's rage thresholds: a bleed stops them
   from slipping back into stealth.

State SecretProbe may not read today: whether the target is a player, its class and (for druids) its form; its
cast or channel, spell and interruptibility; its buffs with dispel types; its debuffs (snares, roots, our Rend and
Thunder Clap); its movement speed; melee range.

## Gear (measured)

- Profile `profiles/warrior_pvp_prot_gear.json` (every obtainable item, honor gear up to rank 9, Greater Insignia
  of the Horde required), arena round `warrior_pvp_prot_gear-20261122-r02` and a set-aware gear search from its
  winner (`~/.cache/forever-arena/gear-search/warrior_pvp_prot_gear.request.json`), forever-arena fd61e90,
  upstream c868e4a31c. WoWSims link: https://tinyurl.com/29a4blfl
- Score: damage dealt before death (DPS x character-sheet health / damage taken per second, per fight), 30-120 s
  fights, half against a two-handed melee player, a quarter each against a Frost and a Shadow caster
  (`profiles/banks/pvp_mixed.json`, opponent target 100100 in `engine/pvp.go`: spells roll hit and partial
  resist; your attacks never glance and are never blocked). The original tank set scored 16,015; round 2's winner
  20,783 (confirmed on 5,000 fights); the gear search's set 23,387 on fresh fights.
- Set: Faceguard, Breastplate, Wristguards, Handguards, Legguards and Sabatons of Heroism; Amulet of the Darkmoon;
  Defiler's Plate Spaulders; Shifting Cloak; Premier Legionnaire's Mortarplate Girdle; Mark of the Dragon Lord;
  Don Julio's Band; Arena Grand Master; Greater Insignia of the Horde; Dragon's Call (Crusader); The Immovable
  Object; Outrider's Bow.
- The two on-use items are pressed by Jordan: Mark of the Dragon Lord lasts 30 minutes and is a pre-buff; Arena
  Grand Master's 20-second shield is worth about 13% of the score when pressed at the start of each fight, and
  its 9-minute cooldown means most fights in a battleground go without it, when Defender's Grip Stabilizer (the
  round's trinket) scores about the same.
- Stat values on this set, against 10 Stamina (100 health) = 1.00: 1% expertise 1.88, 10 defense 1.53, 10 block
  value 1.46, 1% parry 1.30, 1% dodge 1.29, 1% hit 1.24, 10 Agility 1.23, 1% crit 1.00, 100 armor 0.50,
  10 Strength 0.50, 20 attack power 0.50, 10 Frost resistance 0.47 (2.21% against the Frost caster alone, twice
  10 Stamina's 1.13%), 10 Shadow resistance 0.45, 1% haste 0.30, 1% block 0.04. Avoidance, defense and armor
  count only against melee; resistances only against their caster; Stamina, crit and hit against everyone.
  Block value pays through Shield Slam's damage as well as blocked hits; block chance is worth nothing while
  Shield Block covers the hits.
