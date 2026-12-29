import { createRoot } from 'react-dom/client';
import '../src/features/strategy/StrategyTheme.css';
import '../src/features/strategy/QuantHome.css';
import { LongHorizon } from '../src/features/strategy/LongHorizon';

const snapshot = JSON.parse(document.getElementById('report')!.textContent!);
const root = document.getElementById('root')!;
createRoot(root).render(<LongHorizon snapshot={snapshot} initialView={root.dataset.view} />);
