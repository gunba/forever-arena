// Runs the preset exporter with the upstream UI's aliases and test setup, without touching the upstream tree.
import path from 'node:path';
import { fileURLToPath } from 'node:url';

import upstream from '../../upstream/vitest.config.mts';

const here = path.dirname(fileURLToPath(import.meta.url));

export default {
	...upstream,
	root: path.resolve(here, '../../upstream'),
	test: {
		...upstream.test,
		globals: true,
		include: [path.resolve(here, 'export.test.ts')],
		dir: here,
	},
};
