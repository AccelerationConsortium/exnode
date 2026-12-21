import {
  createContext,
  useCallback,
  useContext,
  useMemo,
  useState,
  type ReactNode,
} from 'react';

const STORAGE_KEY = 'exnode-simulator-mode';

type SimulatorContextValue = readonly [boolean, (v: boolean) => void];

const SimulatorModeContext = createContext<SimulatorContextValue | null>(null);

function readStorage(): boolean {
  try {
    return typeof window !== 'undefined' && localStorage.getItem(STORAGE_KEY) === 'true';
  } catch {
    return false;
  }
}

export function SimulatorModeProvider({ children }: { children: ReactNode }) {
  const [simulatorMode, setState] = useState(readStorage);

  const setSimulatorMode = useCallback((v: boolean) => {
    setState(v);
    try {
      localStorage.setItem(STORAGE_KEY, v ? 'true' : 'false');
    } catch {
      /* ignore */
    }
  }, []);

  const value = useMemo(
    () => [simulatorMode, setSimulatorMode] as const,
    [simulatorMode, setSimulatorMode],
  );

  return <SimulatorModeContext.Provider value={value}>{children}</SimulatorModeContext.Provider>;
}

/** Simulator mode for device commands, persisted and shared (Controls + header E-Stop). */
export function useSimulatorMode(): SimulatorContextValue {
  const ctx = useContext(SimulatorModeContext);
  if (!ctx) {
    throw new Error('useSimulatorMode must be used within SimulatorModeProvider');
  }
  return ctx;
}
