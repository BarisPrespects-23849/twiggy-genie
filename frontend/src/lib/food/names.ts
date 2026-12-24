/** "Aloo Paratha (Large)" is "aloo paratha"; "Veg Thali (Coastal)" is a name of its own. */
export const dishKey = (name: string): string =>
  name
    .trim()
    .toLowerCase()
    .replace(/\s*\((regular|large|special|combo)\)$/, "");
