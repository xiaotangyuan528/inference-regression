import { decide } from './dsh.mjs';

export function createController(manifest) {
  if (manifest.mode === 'dsh') {
    return { next: decide, limit: manifest.config.dsh.maxDecisions };
  }
  return {
    limit: manifest.workflow.length + 1,
    next({ workflow }, state) {
      const step = workflow.find(({ id }) => !state.steps[id]);
      return step ? { action: 'run', step: step.id } : { action: 'finish' };
    },
  };
}
