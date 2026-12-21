import type { OvernightCloseDirection } from './overnightDirectionTypes';

export function directionBand(probability: number) {
  return probability >= .55 ? 1 : probability <= .45 ? -1 : 0;
}

export function isBaselineDirection(direction?: OvernightCloseDirection) {
  return direction?.assessmentStatus === 'BASELINE_ONLY' || direction?.selectedModel === 'PRIOR';
}
