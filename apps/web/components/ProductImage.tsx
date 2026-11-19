"use client";

import React, { useState } from "react";
import {
  Coffee,
  Dumbbell,
  Footprints,
  Headphones,
  PawPrint,
  Mountain,
  Package,
  Shirt,
  Sofa,
  Sparkles,
  Watch,
  type LucideIcon,
} from "lucide-react";

// Keys match CATEGORY_TAXONOMY in apps/api/app/llm.py.
const CATEGORY_STYLE: Record<string, { icon: LucideIcon; label: string; tint: string }> = {
  apparel: { icon: Shirt, label: "Apparel", tint: "from-indigo-500/25 to-purple-500/10 text-indigo-300" },
  footwear: { icon: Footprints, label: "Footwear", tint: "from-teal-500/25 to-cyan-500/10 text-teal-300" },
  fitness_wellness: { icon: Dumbbell, label: "Fitness & Wellness", tint: "from-emerald-500/25 to-teal-500/10 text-emerald-300" },
  beauty_personal_care: { icon: Sparkles, label: "Beauty & Personal Care", tint: "from-pink-500/25 to-rose-500/10 text-pink-300" },
  home: { icon: Sofa, label: "Home", tint: "from-amber-500/25 to-orange-500/10 text-amber-300" },
  food_beverage: { icon: Coffee, label: "Food & Beverage", tint: "from-orange-500/25 to-red-500/10 text-orange-300" },
  accessories: { icon: Watch, label: "Accessories", tint: "from-violet-500/25 to-fuchsia-500/10 text-violet-300" },
  outdoor: { icon: Mountain, label: "Outdoor", tint: "from-lime-500/25 to-emerald-500/10 text-lime-300" },
  tech_accessories: { icon: Headphones, label: "Tech Accessories", tint: "from-sky-500/25 to-blue-500/10 text-sky-300" },
  pet_supplies: { icon: PawPrint, label: "Pet Supplies", tint: "from-yellow-500/25 to-amber-500/10 text-yellow-300" },
  other: { icon: Package, label: "Other", tint: "from-white/10 to-white/[0.02] text-white/50" },
};
const FALLBACK = { icon: Package, label: "Uncategorized", tint: "from-white/10 to-white/[0.02] text-white/50" };

/** The categories a product can be given, in the API's order, with their labels. */
export const CATEGORY_OPTIONS = Object.entries(CATEGORY_STYLE).map(([value, style]) => ({ value, label: style.label }));

export function categoryLabel(category: string | null | undefined): string {
  return (category && CATEGORY_STYLE[category]?.label) || (category ?? FALLBACK.label);
}

/** The product's own photo when it has one; otherwise a generic
 * illustration for its category. A broken image URL falls back too. */
export function ProductImage({
  src,
  category,
  alt,
  className = "",
  iconClassName = "h-10 w-10",
  contain = false,
}: {
  src: string | null | undefined;
  category: string | null | undefined;
  alt: string;
  className?: string;
  iconClassName?: string;
  contain?: boolean; // the whole photo on white (marketplace listings), rather than cropped to fill
}) {
  const [failed, setFailed] = useState(false);
  const style = (category && CATEGORY_STYLE[category]) || FALLBACK;
  const Icon = style.icon;

  if (src && !failed) {
    return (
      // Arbitrary client-hosted images, so a plain <img> rather than
      // next/image (which needs every remote host allow-listed).
      // eslint-disable-next-line @next/next/no-img-element
      <img
        src={src}
        alt={alt}
        loading="lazy"
        referrerPolicy="no-referrer"
        onError={() => setFailed(true)}
        className={`${contain ? "object-contain bg-white p-0.5" : "object-cover bg-white/[0.03]"} ${className}`}
      />
    );
  }
  return (
    <div
      role="img"
      aria-label={`${style.label} product`}
      className={`flex items-center justify-center bg-gradient-to-br ${style.tint} ${className}`}
    >
      <Icon className={iconClassName} strokeWidth={1.4} />
    </div>
  );
}
