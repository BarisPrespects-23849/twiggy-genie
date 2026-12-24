"use client";

import { useEffect, useState, type ReactNode } from "react";

import { Sheet } from "@/components/ui/sheet";
import { cn } from "@/lib/cn";

import { Sidebar, SidebarToggle, type SidebarProps } from "./sidebar";

/** iOS Safari lays its keyboard over the page. This lifts the composer by exactly that much. */
function useKeyboardInset() {
  useEffect(() => {
    const view = window.visualViewport;
    if (!view) return;
    const update = () => {
      const hidden = Math.max(0, window.innerHeight - view.height - view.offsetTop);
      document.documentElement.style.setProperty("--keyboard", `${hidden}px`);
    };
    view.addEventListener("resize", update);
    view.addEventListener("scroll", update);
    return () => {
      view.removeEventListener("resize", update);
      view.removeEventListener("scroll", update);
    };
  }, []);
}

/** Beside the workspace. It keeps what it showed last while it closes, and does not move when it is there from the start. */
function Panel({ children }: { children: ReactNode | null }) {
  const open = children !== null;
  const [last, setLast] = useState(children);
  const [moves, setMoves] = useState(!open);
  if (open && last !== children) setLast(children);
  if (!open && !moves) setMoves(true);
  useEffect(() => {
    if (open) return;
    const timer = setTimeout(() => setLast(null), 340);
    return () => clearTimeout(timer);
  }, [open]);
  const shown = open ? children : last;
  if (!shown) return null;
  return (
    <aside
      id={open ? "order" : undefined}
      tabIndex={-1}
      aria-label="Your order"
      inert={!open}
      className={cn(
        "hidden shrink-0 overflow-hidden outline-none transition-[width] duration-300 ease-settle lg:block",
        open ? "w-[21.5rem] xl:w-[24rem] wide:w-[25rem]" : "w-0",
        open && moves && "animate-widen",
      )}
    >
      <div className="h-full w-[21.5rem] xl:w-[24rem] wide:w-[25rem]">{shown}</div>
    </aside>
  );
}

const skip =
  "sr-only focus:not-sr-only focus:fixed focus:top-3 focus:left-3 focus:z-50 focus:rounded-control focus:bg-ink focus:px-4 focus:py-3 focus:text-ground";

/**
 * Sidebar, workspace, order. The sidebar is open from 1440 px and a rail of icons from 1024 px; the person can switch
 * either way. Below that it is a drawer, and the order is a sheet that the workspace owns.
 */
export function AppShell({
  sidebar,
  bar,
  flush,
  panel,
  children,
}: {
  sidebar: SidebarProps;
  /** The line above the workspace. */
  bar: ReactNode;
  /** The welcome page reaches to the top edge on wide screens: what the line still holds floats over it. */
  flush: boolean;
  /** Null hides the region, and the workspace takes its width. */
  panel: ReactNode | null;
  children: ReactNode;
}) {
  const [drawer, setDrawer] = useState(false);
  /** Null: whatever suits the width. */
  const [open, setOpen] = useState<boolean | null>(null);
  useKeyboardInset();

  return (
    <div className="flex h-full min-h-0">
      <nav aria-label="Shortcuts" className="contents">
        <a href="#workspace" className={skip}>
          Skip to the main part
        </a>
        {panel && (
          <a href="#order" className={cn(skip, "max-lg:hidden")}>
            Skip to your order
          </a>
        )}
      </nav>

      <div className={cn("hidden w-60 shrink-0", open === null ? "wide:block" : open && "lg:block")}>
        <Sidebar {...sidebar} toggle={<SidebarToggle label="Collapse the sidebar" onClick={() => setOpen(false)} />} />
      </div>
      <div className={cn("hidden w-[4.5rem] shrink-0", open === null ? "lg:block wide:hidden" : !open && "lg:block")}>
        <Sidebar {...sidebar} rail toggle={<SidebarToggle label="Expand the sidebar" onClick={() => setOpen(true)} />} />
      </div>
      <Sheet open={drawer} onOpenChange={setDrawer} side="left" title="Menu">
        <Sidebar {...sidebar} onNavigate={() => setDrawer(false)} />
      </Sheet>

      <div className="relative flex min-w-0 flex-1 flex-col">
        <header className={cn("flex h-15 shrink-0 items-center gap-1 px-2 lg:px-6 short:h-12", flush && "lg:absolute lg:top-0 lg:right-0 lg:z-10")}>
          <span className="lg:hidden">
            <SidebarToggle label="Open the menu" onClick={() => setDrawer(true)} />
          </span>
          {bar}
        </header>
        <main id="workspace" tabIndex={-1} className="flex min-h-0 flex-1 flex-col outline-none">
          {children}
        </main>
      </div>

      <Panel>{panel}</Panel>
    </div>
  );
}
