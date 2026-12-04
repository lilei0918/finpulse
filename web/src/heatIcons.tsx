import {
  ArrowLeftRight, Atom, BadgeDollarSign, Blocks, Bot, BrainCircuit, Cable, Car, Cloud, Coins,
  Cpu, CreditCard, Factory, Film, Fuel, Gem, Globe, HeartPulse, Landmark, Layers, LayoutGrid,
  Orbit, Package, PieChart, Pill, Rocket, Server, Shield, ShoppingBag, Sparkles, TrendingUp, Zap,
  type LucideIcon,
} from "lucide-react";

export const HEAT_ICONS: Record<string, LucideIcon> = {
  bitcoin: BadgeDollarSign, cpu: Cpu, cloud: Cloud, brain: BrainCircuit, server: Server,
  cable: Cable, shield: Shield, blocks: Blocks, sparkles: Sparkles, zap: Zap, atom: Atom,
  fuel: Fuel, gem: Gem, globe: Globe, film: Film, shopping: ShoppingBag, car: Car,
  bank: Landmark, card: CreditCard, exchange: ArrowLeftRight, coins: Coins, rocket: Rocket,
  bot: Bot, orbit: Orbit, pill: Pill, heart: HeartPulse, pie: PieChart, layers: Layers,
  trend: TrendingUp, package: Package, currency: Coins, factory: Factory, grid: LayoutGrid,
};

export function heatIcon(key: string): LucideIcon {
  return HEAT_ICONS[key] || LayoutGrid;
}
