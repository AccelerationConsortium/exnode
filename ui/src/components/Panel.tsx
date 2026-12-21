import { cn } from '@/lib/utils';
import { ReactNode } from 'react';

interface PanelProps {
  title?: string;
  icon?: ReactNode;
  children: ReactNode;
  className?: string;
  /** Merged into the padded body wrapper (e.g. flex-1 for fill-height layouts). */
  contentClassName?: string;
  headerRight?: ReactNode;
}

export function Panel({ title, icon, children, className, contentClassName, headerRight }: PanelProps) {
  return (
    <div className={cn('panel', className)}>
      {title && (
        <div className="panel-header">
          {icon && <span className="text-primary">{icon}</span>}
          <h3 className="font-semibold text-sm uppercase tracking-wider flex-1">{title}</h3>
          {headerRight}
        </div>
      )}
      <div className={cn('p-4', contentClassName)}>{children}</div>
    </div>
  );
}
