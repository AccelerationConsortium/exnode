import { ReactNode } from 'react';
import { ThemeProvider } from 'next-themes';
import { SidebarProvider, SidebarTrigger } from '@/components/ui/sidebar';
import { AppSidebar } from './AppSidebar';
import { HeaderEmergencyStop } from './HeaderEmergencyStop';
import { HeaderStatus } from './HeaderStatus';
import { ThemeToggle } from '@/components/ThemeToggle';
import { EStopCommandProvider } from '@/contexts/EStopCommandContext';

interface AppLayoutProps {
  children: ReactNode;
}

export function AppLayout({ children }: AppLayoutProps) {
  return (
    <ThemeProvider attribute="class" defaultTheme="light" enableSystem>
      <EStopCommandProvider>
        <SidebarProvider>
        {/* h-svh + min-h-0: lock shell to viewport; only the content region scrolls so the header stays visible */}
        <div className="flex h-svh min-h-0 w-full overflow-hidden">
          <AppSidebar />
          <main className="flex min-h-0 min-w-0 flex-1 flex-col overflow-hidden">
            <header className="flex h-14 shrink-0 items-center gap-2 border-b border-border bg-card/80 px-4 backdrop-blur supports-[backdrop-filter]:bg-card/60 z-20">
              <SidebarTrigger className="mr-1 shrink-0 sm:mr-2" />
              <HeaderStatus />
              <div className="min-w-0 flex-1" />
              <div className="flex shrink-0 items-center gap-1.5 sm:gap-2">
                <HeaderEmergencyStop />
                <ThemeToggle />
              </div>
            </header>
            <div className="min-h-0 flex-1 overflow-y-auto overflow-x-hidden p-6">
              {children}
            </div>
          </main>
        </div>
        </SidebarProvider>
      </EStopCommandProvider>
    </ThemeProvider>
  );
}
