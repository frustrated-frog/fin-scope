// Preserve the side of the strict decision boundary when rounding the displayed probability.
export function openingProbability(value: number) {
  const shown = `${(value * 100).toFixed(2)}%`;
  if (shown === '50.00%' && value !== .5) {
    return (value > .5 ? '>' : '<') + shown;
  }
  return shown;
}
