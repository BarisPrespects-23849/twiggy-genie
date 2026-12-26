import type { OrderStatus } from "./contracts/chat.ts";

/** One word for each step, the same everywhere it is shown. */
export const STEP: Record<OrderStatus, string> = {
  PLACED: "Order placed",
  ACCEPTED: "Accepted",
  PREPARING: "Cooking",
  OUT_FOR_DELIVERY: "On the way",
  DELIVERED: "Delivered",
  CANCELLED: "Cancelled",
};

/** The same as a step the order has just reached, told to somebody who is doing something else. */
export const reachedNow = (status: OrderStatus, restaurant: string): string =>
  status === "DELIVERED" ? `Your order from ${restaurant} is delivered. Enjoy your meal.` : status === "CANCELLED" ? `Your order from ${restaurant} is cancelled.` : meansNow(status, restaurant);

/** What that means for the person. Only what the status itself says: we know no courier and no location. */
export function meansNow(status: OrderStatus, restaurant: string): string {
  switch (status) {
    case "PLACED":
      return `Waiting for ${restaurant} to accept it.`;
    case "ACCEPTED":
      return `${restaurant} has your order and will start cooking soon.`;
    case "PREPARING":
      return `${restaurant} is cooking your food.`;
    case "OUT_FOR_DELIVERY":
      return `Your food has left ${restaurant}.`;
    case "DELIVERED":
      return "Enjoy your meal.";
    case "CANCELLED":
      return `${restaurant} will not cook it, and nothing will be delivered.`;
  }
}
