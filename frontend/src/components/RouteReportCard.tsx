'use client';

import React, { useState } from 'react';
import { Minus, Navigation, Plus } from 'lucide-react';
import RouteReportPanel from '@/components/RouteReportPanel';

/** The route & traffic panel in the left column: a closed card like the Recon one (Vergilius has no tabbed Tools card). */
export default function RouteReportCard(props: React.ComponentProps<typeof RouteReportPanel>) {
  const [isMinimized, setIsMinimized] = useState(true);
  return (
    <div className="pointer-events-auto flex-shrink-0 border border-cyan-700/40 bg-black/75 backdrop-blur-sm shadow-[0_0_18px_rgba(34,211,238,0.10)]">
      <div
        className="flex items-center justify-between border-b border-cyan-700/30 bg-cyan-950/20 px-3 py-2.5 cursor-pointer hover:bg-cyan-950/40 transition-colors"
        onClick={() => setIsMinimized((prev) => !prev)}
      >
        <div className="flex items-center gap-2">
          <Navigation size={16} className="text-emerald-400" />
          <span className="text-[12px] font-mono font-bold tracking-widest text-emerald-400">ROUTE &amp; TRAFFIC</span>
        </div>
        {isMinimized ? <Plus size={16} className="text-cyan-400" /> : <Minus size={16} className="text-cyan-400" />}
      </div>
      {/* kept mounted while closed so a route already drawn on the map keeps its panel state */}
      <div hidden={isMinimized}>
        <RouteReportPanel {...props} />
      </div>
    </div>
  );
}
