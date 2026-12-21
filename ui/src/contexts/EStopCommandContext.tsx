import {
  createContext,
  useCallback,
  useContext,
  useMemo,
  useState,
  type ReactNode,
} from 'react';

import { isExnodeName } from '@/lib/exnodeTargets';

const TARGET_KEY = 'exnodefactory:commandTarget';
const LATCH_KEY = 'exnodefactory:eStopLatchTarget';


function readTarget(): string | null {
  try {
    const raw = sessionStorage.getItem(TARGET_KEY);
    if (raw && isExnodeName(raw)) return raw;
  } catch {
    /* ignore */
  }
  return null;
}

function readLatch(): string | null {
  try {
    const raw = sessionStorage.getItem(LATCH_KEY);
    if (raw && isExnodeName(raw)) return raw;
  } catch {
    /* ignore */
  }
  return null;
}

type EStopCommandContextValue = {
  /** ExNode whose driver receives header E-stop / release (set from Controls when user picks an ExNode). */
  commandTarget: string | null;
  setCommandTarget: (t: string | null) => void;
  /** After a successful header E-stop, which ExNode must be released (persisted across navigations). */
  latchTarget: string | null;
  setLatchTarget: (t: string | null) => void;
};

const EStopCommandContext = createContext<EStopCommandContextValue | null>(null);

export function EStopCommandProvider({ children }: { children: ReactNode }) {
  const [commandTarget, setCommandTargetState] = useState<string | null>(readTarget);
  const [latchTarget, setLatchTargetState] = useState<string | null>(readLatch);

  const setCommandTarget = useCallback((t: string | null) => {
    setCommandTargetState(t);
    setLatchTargetState((prev) => {
      const next = prev != null && t != null && prev !== t ? null : prev;
      try {
        if (next) sessionStorage.setItem(LATCH_KEY, next);
        else sessionStorage.removeItem(LATCH_KEY);
      } catch {
        /* ignore */
      }
      return next;
    });
    try {
      if (t) sessionStorage.setItem(TARGET_KEY, t);
      else sessionStorage.removeItem(TARGET_KEY);
    } catch {
      /* ignore */
    }
  }, []);

  const setLatchTarget = useCallback((t: string | null) => {
    setLatchTargetState(t);
    try {
      if (t) sessionStorage.setItem(LATCH_KEY, t);
      else sessionStorage.removeItem(LATCH_KEY);
    } catch {
      /* ignore */
    }
  }, []);

  const value = useMemo(
    () => ({
      commandTarget,
      setCommandTarget,
      latchTarget,
      setLatchTarget,
    }),
    [commandTarget, setCommandTarget, latchTarget, setLatchTarget],
  );

  return <EStopCommandContext.Provider value={value}>{children}</EStopCommandContext.Provider>;
}

export function useEStopCommand() {
  const ctx = useContext(EStopCommandContext);
  if (!ctx) {
    throw new Error('useEStopCommand must be used within EStopCommandProvider');
  }
  return ctx;
}
