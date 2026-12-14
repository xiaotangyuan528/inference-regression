import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { spawnSync } from 'node:child_process';
import { randomUUID } from 'node:crypto';
import { fileURLToPath } from 'node:url';

const repo = fileURLToPath(new URL('../', import.meta.url));
for (const candidate of [false, true]) {
  const workflow = path.join(repo, candidate ? 'workflows/daily-wheel.json' : 'workflows/daily.json');
  const steps = [...(candidate ? ['download'] : ['source','build']), 'install','start','write','restart','readback'];
  const failure = candidate ? 'download' : 'build';
  for (const mode of ['script', 'dsh']) {
    for (const fail of [false, true]) {
      test(mode + (fail ? ' blocks downstream work on ' + failure + ' error' : ' runs ' + steps.length + ' daily tasks'), t => {
        const temp = fs.mkdtempSync(path.join(os.tmpdir(), 'daily-regression-'));
        t.after(() => fs.rmSync(temp, {recursive:true, force:true}));
        const task = path.join(temp, 'task.cjs');
        fs.writeFileSync(task, `
          const fs = require('node:fs'), p = require('node:path');
          const step = process.argv[2];
          if (step === '${failure}' && ${fail}) process.exit(1);
          if (['write','readback'].includes(step)) {
            const out = p.join(process.env.RUN_OUTPUT,step);
            fs.mkdirSync(out);
            fs.writeFileSync(p.join(out,'test-report.json'), JSON.stringify({checked:1,passed:1,failed:0}));
          }
        `);
        const agent = path.join(temp, 'agent.cjs');
        fs.writeFileSync(agent,`
          const {workflow,states} = JSON.parse(process.argv.at(-1).split('\\n').at(-1));
          const step = workflow.find(s => !states[s.id]);
          console.log(JSON.stringify(step ? {action:'run',step:step.id} : {action:'finish'}));
        `);
        const configFile = path.join(temp,'config.json'), runId = randomUUID();
        fs.writeFileSync(configFile, JSON.stringify({runId, workflow, resourceKey:'fixture',
          runsDir:temp, adapter:'process', taskShell:process.execPath, taskScript:task,
          dsh:{execution:'process',command:[process.execPath,agent]}
        }));
        const run = spawnSync(process.execPath, ['cli.mjs','run',mode,'success','--config',configFile],
          {cwd:repo, encoding:'utf8'});
        assert.equal(run.status, fail ? 2 : 0, run.stderr + run.stdout);
        const read = name => JSON.parse(fs.readFileSync(path.join(temp,runId,name)));
        assert.ok(fs.existsSync(path.join(temp,runId,'result.json')), run.stderr + run.stdout);
        const result = read('result.json');
        assert.equal(read('manifest.json').mode, mode);
        assert.deepEqual(Object.keys(result.steps), steps, result.orchestratorError ?? run.stdout);
        assert.equal(result.steps.readback.state, fail ? 'skipped' : 'succeeded');
        assert.deepEqual(read('decision-0.json'), {action:'run',step:steps[0]});
        assert.equal(result.cleanup.status,'clean');
      });
    }
  }
}
