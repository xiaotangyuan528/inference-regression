import { resolve } from 'node:path';
import { pathToFileURL } from 'node:url';
import { main } from '../../scripts/daily/run-dsh.mjs';
export { normalizeSse } from '../../scripts/daily/run-dsh.mjs';

if (process.argv[1] && import.meta.url === pathToFileURL(resolve(process.argv[1])).href) {
  try {
    process.exitCode = await main();
  } catch (error) {
    console.error(error.message);
    process.exitCode = 2;
  }
}
