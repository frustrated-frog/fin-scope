import { tone } from './longHorizonReport';

type Bar = { date: string; value: number; label: string; matched?: boolean };

export function ParticipationRibbon({ label, bars, selected, choose }: {
  label: string; bars: Bar[]; selected: number; choose: (i: number) => void;
}) {
  const scale = Math.max(.0001, ...bars.map(b => Math.abs(b.value)));
  return <div className="lh-month-ribbon" role="group" aria-label={label}>
    {bars.map(({ date, value, label: title, matched = true }, i) => {
      const height = Math.abs(value) / scale * 46;
      return <button type="button" key={date} title={title} aria-label={title}
        aria-pressed={selected === i} data-matched={matched}
        onClick={() => choose(i)} tabIndex={selected === i ? 0 : -1} onKeyDown={e => {
          if (e.key !== 'ArrowLeft' && e.key !== 'ArrowRight') {
            return;
          }
          e.preventDefault();
          const next = i + (e.key === 'ArrowLeft' ? -1 : 1);
          const node = e.currentTarget.parentElement?.children[next];
          if (node instanceof HTMLButtonElement) {
            choose(next);
            node.focus();
          }
        }}>
        <i className={tone(value)} style={{ height: height + '%', top: (value > 0 ? 50 - height : 50) + '%' }} />
        {(i === 0 || bars.length <= 8 || (date.slice(5, 7) === '01' && i > 3 && i < bars.length - 3)) &&
          <small>{date.slice(0, 4)}</small>}
      </button>;
    })}
  </div>;
}
