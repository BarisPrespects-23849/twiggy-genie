import { cn } from "@/lib/cn";
import { rupees } from "@/lib/format";

/** The total against what the person usually spends. The bar is full at the budget; past it, the words say by how much. */
export function Budget({ total, budget, className }: { total: number; budget: number; className?: string }) {
  const over = total - budget;
  return (
    <div className={className}>
      <p className={cn("figures text-small", over > 0 ? "text-saffron" : "text-soft")}>
        {over > 0 ? `${rupees(over)} above your usual ${rupees(budget)}` : `${rupees(-over)} left of your usual ${rupees(budget)}`}
      </p>
      <div aria-hidden className="mt-2 h-1.5 overflow-hidden rounded-full bg-lifted">
        <div
          className={cn("h-full rounded-full transition-[width] duration-300 ease-settle", over > 0 ? "bg-saffron" : "bg-leaf")}
          style={{ width: `${Math.min(100, (total / budget) * 100)}%` }}
        />
      </div>
    </div>
  );
}
