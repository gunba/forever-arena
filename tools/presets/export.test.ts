// Writes every DPS and tank preset build of the upstream UI as a full player request, so arena profiles start from
// exactly what the official sim offers. Run through tools/presets/export.sh; vitest supplies the UI aliases.
import { Debuffs, IndividualBuffs, PartyBuffs, RaidBuffs } from '@generated/proto/buffs';
import { APLRotation, APLRotation_Type } from '@generated/proto/apl';
import { Player as PlayerProto } from '@generated/proto/api';
import { ConsumesSpec, Encounter as EncounterProto, Spec } from '@generated/proto/common';
import { PlayerClasses } from '@sim/player/classes';
import { PlayerSpecs } from '@sim/player/specs';
import { specTypeFunctions, withSpec } from '@sim/proto/spec_functions';
import { Encounter } from '@sim/raid/encounter';
import fs from 'node:fs';
import path from 'node:path';
import BalanceSpec from '@specs/druid/balance/spec';
import FeralSpec from '@specs/druid/feralcat/spec';
import HunterSpec from '@specs/hunter/dps/spec';
import MageSpec from '@specs/mage/dps/spec';
import ProtectionPaladinSpec from '@specs/paladin/protection/spec';
import RetributionSpec from '@specs/paladin/retribution/spec';
import PriestSpec from '@specs/priest/dps/spec';
import RogueSpec from '@specs/rogue/dps/spec';
import ElementalSpec from '@specs/shaman/elemental/spec';
import EnhancementSpec from '@specs/shaman/enhancement/spec';
import WarlockSpec from '@specs/warlock/dps/spec';
import WarriorSpec from '@specs/warrior/dps/spec';
import ProtectionWarriorSpec from '@specs/warrior/protection/spec';

const SPECS: Array<[string, string, any]> = [
	['balance', 'druid/balance', BalanceSpec],
	['feral', 'druid/feralcat', FeralSpec],
	['hunter', 'hunter/dps', HunterSpec],
	['mage', 'mage/dps', MageSpec],
	['retribution', 'paladin/retribution', RetributionSpec],
	['paladin_protection', 'paladin/protection', ProtectionPaladinSpec],
	['priest', 'priest/dps', PriestSpec],
	['rogue', 'rogue/dps', RogueSpec],
	['elemental', 'shaman/elemental', ElementalSpec],
	['enhancement', 'shaman/enhancement', EnhancementSpec],
	['warlock', 'warlock/dps', WarlockSpec],
	['warrior', 'warrior/dps', WarriorSpec],
	['warrior_protection', 'warrior/protection', ProtectionWarriorSpec],
];
// Specs the UI runs as the raid's main tank: the encounter's targets attack the player.
const TANK_SPECS = new Set(['warrior_protection', 'paladin_protection']);

const out = process.env.PRESET_EXPORT_DIR as string;

const slug = (text: string) =>
	text
		.toLowerCase()
		.replace(/[^a-z0-9]+/g, '_')
		.replace(/^_|_$/g, '');

test('export DPS and tank preset builds', () => {
	fs.mkdirSync(out, { recursive: true });
	const index: any[] = [];
	for (const [family, dir, def] of SPECS) {
		const spec: Spec = def.spec;
		const defaults = def.defaults;
		const builds: any[] = def.presets.builds?.length ? def.presets.builds : [{ name: 'Default' }];
		for (const build of builds) {
			const settings = build.settings ?? {};
			const other = defaults.other ?? {};
			let rotation: APLRotation | undefined = build.rotation?.rotation?.rotation ?? defaults.aplRotation;
			let rotationSource = build.rotation ? 'build' : 'defaults';
			if (rotation?.type === APLRotation_Type.TypeSimple && def.simpleRotation && rotation.simple) {
				// The spec's simple-rotation generator turns the preset's toggles into the APL the UI would run.
				try {
					const simple = specTypeFunctions[spec].rotationFromJson(JSON.parse(rotation.simple.specRotationJson || '{}'));
					rotation = def.simpleRotation(undefined, simple, rotation.simple.cooldowns ?? {});
					rotationSource = `simple; generated`;
				} catch (error) {
					rotationSource = `simple; generator failed: ${error}`;
				}
			}
			if (!rotation || rotation.type !== APLRotation_Type.TypeAPL) {
				const apl = def.presets.rotations.find((r: any) => r.rotation?.rotation?.type === APLRotation_Type.TypeAPL);
				rotationSource = rotation ? `simple; first APL preset ${apl?.name}` : `first APL preset ${apl?.name}`;
				rotation = apl?.rotation?.rotation;
			}
			const specOptions = specTypeFunctions[spec].optionsCreate();
			Object.assign(specOptions, defaults.specOptions, settings.specOptions ?? {});
			if (defaults.specOptions?.classOptions || settings.specOptions?.classOptions)
				(specOptions as any).classOptions = { ...defaults.specOptions?.classOptions, ...settings.specOptions?.classOptions };
			const playerOptions = settings.playerOptions ?? {};
			let player = PlayerProto.create({
				name: build.name,
				class: PlayerSpecs.fromProto(spec).classID,
				race: settings.race ?? other.race ?? PlayerClasses.fromProto(PlayerSpecs.fromProto(spec).classID).races[0],
				equipment: build.gear?.gear ?? defaults.gear,
				itemSwap: settings.itemSwap ?? defaults.itemSwap,
				consumables: ConsumesSpec.clone(settings.consumables ?? defaults.consumables),
				buffs: IndividualBuffs.clone(settings.buffs ?? defaults.individualBuffs),
				talentsString: build.talents?.data?.talentsString ?? defaults.talents.talentsString,
				rotation,
				profession1: other.profession1,
				profession2: other.profession2,
				reactionTimeMs: playerOptions.reactionTimeMs ?? other.reactionTime ?? 100,
				channelClipDelayMs: playerOptions.channelClipDelayMs ?? other.channelClipDelay ?? 0,
				distanceFromTarget: playerOptions.distanceFromTarget ?? other.distanceFromTarget ?? 0,
				// A tank faces the boss, so the boss can parry and block its attacks (as upstream's tank tests set it).
				inFrontOfTarget: playerOptions.inFrontOfTarget ?? TANK_SPECS.has(family),
				healingModel: other.healingModel,
			});
			player = withSpec(spec, player, specOptions);
			const encounter: EncounterProto = build.encounter?.encounter ?? defaults.encounter?.encounter ?? Encounter.defaultEncounterProto();
			const record = {
				family,
				uiPath: dir,
				spec: Spec[spec],
				build: build.name,
				group: build.group ?? '',
				rotationSource,
				gearPreset: build.gear?.name ?? 'defaults',
				talentsPreset: build.talents?.name ?? 'defaults',
				rotationPreset: build.rotation?.name ?? '',
				player: PlayerProto.toJson(player),
				partyBuffs: PartyBuffs.toJson(settings.partyBuffs ?? defaults.partyBuffs),
				raidBuffs: RaidBuffs.toJson(settings.raidBuffs ?? defaults.raidBuffs),
				debuffs: Debuffs.toJson(settings.debuffs ?? defaults.debuffs),
				encounter: EncounterProto.toJson(encounter),
				// The UI makes a tank spec's player the raid's only tank (settings/model/apply_defaults.ts).
				tanks: TANK_SPECS.has(family) ? [{ type: 'Player', index: 0 }] : [],
			};
			const file = `${family}__${slug([build.group, build.name].filter(Boolean).join(' '))}.json`;
			fs.writeFileSync(path.join(out, file), JSON.stringify(record, null, 1) + '\n');
			index.push({ file, family, spec: record.spec, build: build.name, rotationSource });
		}
	}
	fs.writeFileSync(path.join(out, 'index.json'), JSON.stringify(index, null, 1) + '\n');
	expect(index.length).toBeGreaterThan(10);
});
