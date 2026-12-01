export function NumberField({
  label,
  value,
  range,
  multiplier = 1,
  onChange,
}: {
  label: string;
  value: number;
  range: number[];
  multiplier?: number;
  onChange: (n: number) => void;
}) {
  const shown = Number((value * multiplier).toFixed(3));
  return (
    <label>
      {label}
      <input
        key={shown}
        aria-label={label}
        type="number"
        defaultValue={shown}
        min={range[0] * multiplier}
        max={range[1] * multiplier}
        step={multiplier === 100 ? 0.1 : label.includes('动量') ? 0.01 : 1}
        onKeyDown={(e) => {
          if (e.key === 'Enter') {
            e.currentTarget.blur();
          }
        }}
        onBlur={(e) => {
          const input = e.currentTarget;
          if (!input.value || !input.validity.valid) {
            input.value = String(shown);
            return;
          }
          if (input.valueAsNumber !== shown) {
            onChange(input.valueAsNumber / multiplier);
          }
        }}
      />
    </label>
  );
}
