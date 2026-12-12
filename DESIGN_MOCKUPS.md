# Inference Cockpit — UI/UX Design Mockup Concepts

**Date:** 2026-12-12  
**Version:** Dashboard v0.3.0  
**Focus:** Modern polish and professional aesthetics

---

## Executive Summary

The current Inference Cockpit dashboard is functional but feels utilitarian. This document outlines concrete design improvements across six dimensions: **visual hierarchy**, **color system**, **data visualization**, **component polish**, **motion design**, and **information architecture**. Each concept is implementable with the existing stdlib-only constraint and includes specific technical recommendations.

---

## 1. Design Direction: "Precision Instrument"

### Core Philosophy
Move from "developer utility" to "precision instrument" aesthetic. The dashboard should feel like a high-end cockpit display: dense with information but instantly scannable, dark but never heavy, technical but refined.

### Visual Reference Points
- **Not:** Generic SaaS dashboard (too rounded, too friendly)
- **Not:** Cyberpunk/hacker aesthetic (too neon, too busy)
- **Yes:** Bloomberg Terminal meets modern macOS system monitor
- **Yes:** Linear, Vercel dashboard, or Stripe's internal tools

### Key Principles
1. **Density with breathing room** — Pack information but use whitespace strategically
2. **Subtle depth** — Layer via elevation and borders, not just color shifts
3. **Purposeful color** — Every color signals meaning; no decorative accents
4. **Numeric clarity** — Monospace numerics, tabular alignment, instant comparison

---

## 2. Color System Redesign

### Current State
- Neutral grays only (250 → 23 in dark mode)
- Single blue accent (59, 130, 246)
- Status colors: green (34, 197, 94), yellow (234, 179, 8), red (239, 68, 68)

### Proposed Enhancement: Semantic Color Palette

```css
:root {
  /* Base neutrals — cooler, more sophisticated */
  --surface-0: 10 10 11;      /* Deepest background */
  --surface-1: 18 18 19;      /* Main background */
  --surface-2: 24 24 26;      /* Card background */
  --surface-3: 32 32 35;      /* Elevated/hover state */
  --border-subtle: 40 40 44;  /* Card borders */
  --border-strong: 56 56 60;  /* Focus rings, dividers */
  
  /* Text hierarchy */
  --text-primary: 240 240 242;
  --text-secondary: 160 160 168;
  --text-tertiary: 110 110 118;
  --text-disabled: 80 80 88;
  
  /* Semantic colors — more refined */
  --accent-blue: 59 130 246;
  --accent-blue-hover: 79 146 252;
  --accent-green: 52 199 123;   /* Slightly more mint */
  --accent-yellow: 255 199 0;    /* Warmer gold */
  --accent-red: 255 99 99;       /* Softer coral-red */
  --accent-orange: 255 159 10;   /* New: for warnings */
  --accent-purple: 175 82 222;   /* New: for special states */
  
  /* Data visualization */
  --viz-gradient-start: 59 130 246;
  --viz-gradient-end: 175 82 222;
}
```

### Color Usage Rules
- **Blue:** Interactive elements, primary actions, selected states
- **Green:** Healthy, success, above-target performance
- **Yellow/Orange:** Warning, approaching limits, degraded performance
- **Red:** Error, critical threshold exceeded, failure
- **Purple:** Reserved for special states (benchmarking, experimental features)

---

## 3. Typography Refinement

### Current State
- Inter font (400, 500, 600, 700 weights)
- Uppercase labels with letter-spacing
- Good hierarchy but generic

### Proposed Enhancements

#### Font Stack
```css
:root {
  --font-sans: 'Inter', -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif;
  --font-mono: 'SF Mono', Monaco, 'Cascadia Code', 'Courier New', monospace;
  --font-display: 'Inter', sans-serif; /* Keep Inter, but use more deliberately */
}
```

#### Type Scale (8pt base grid)
```css
:root {
  --text-xs: 11px;    /* Meta labels, timestamps */
  --text-sm: 12px;    /* Secondary labels */
  --text-base: 13px;  /* Body text, controls */
  --text-md: 14px;    /* Primary text */
  --text-lg: 16px;    /* Card titles */
  --text-xl: 20px;    /* Section headers */
  --text-2xl: 28px;   /* Stat values */
  --text-3xl: 36px;   /* Hero metrics */
}
```

#### Numeric Display Strategy
```css
.stat-value {
  font-family: var(--font-mono);
  font-variant-numeric: tabular-nums;
  font-weight: 600;
  letter-spacing: -0.02em;
  line-height: 1.1;
}

.stat-unit {
  font-family: var(--font-sans);
  font-size: 0.5em;
  color: var(--text-secondary);
  margin-left: 0.25em;
  font-weight: 500;
}
```

### Label Hierarchy Redesign
**Current:** All uppercase, 11-12px, letter-spacing 0.05-0.08em  
**Problem:** Too much uppercase feels shouty; inconsistent tracking

**Proposed:**
- **Card headers:** 11px, uppercase, `letter-spacing: 0.08em`, `font-weight: 600`
- **Stat labels:** 12px, sentence case, `font-weight: 500`, no letter-spacing
- **Section titles:** 14px, sentence case, `font-weight: 600`
- **Page title:** 20px, sentence case, `font-weight: 700`

---

## 4. Layout & Grid System

### Current State
- Fixed 1200px max-width container
- 2-column stat grid (4-column on desktop)
- Cards stacked vertically

### Proposed: Responsive Grid System

```css
.container {
  max-width: 1400px;  /* Increased for denser layouts */
  margin: 0 auto;
  padding: 0 32px;
}

/* Adaptive stat grid */
.stat-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(240px, 1fr));
  gap: 20px;
  margin-bottom: 24px;
}

/* Dashboard layout */
.dashboard-layout {
  display: grid;
  grid-template-columns: 1fr 320px;  /* Main + sidebar */
  gap: 24px;
  align-items: start;
}

.dashboard-sidebar {
  position: sticky;
  top: 80px;
  display: flex;
  flex-direction: column;
  gap: 16px;
}

/* Mobile: single column */
@media (max-width: 1024px) {
  .dashboard-layout {
    grid-template-columns: 1fr;
  }
  .dashboard-sidebar {
    position: static;
  }
}
```

### Information Architecture Improvement

**Current Flow:**
1. Server Control Bar
2. Stats Section (tiles + speed + memory)
3. Active Models
4. Usage History
5. Cache
6. Three-column row (Requests, Health, Engine)

**Proposed Flow:**
1. **Command Center** (sticky header with server status, quick actions, key metrics)
2. **Live Metrics Dashboard** (2-column: main metrics + memory breakdown sidebar)
3. **Activity Timeline** (recent requests, lane tracking, combined view)
4. **Historical Analysis** (usage history, heatmap, trends)
5. **System Health** (health checks, engine details, cache in expandable sections)

---

## 5. Component Mockups

### 5.1 Command Center (New Sticky Header)

Replace the current top-nav + server control bar with a unified command center:

```html
<div class="command-center">
  <div class="command-center-left">
    <div class="status-indicator status-healthy">
      <span class="pulse-dot"></span>
      <span class="status-text">Splash Running</span>
    </div>
    <div class="command-meta">
      <span class="meta-item">PID 12345</span>
      <span class="meta-separator">•</span>
      <span class="meta-item">qwen4-splash</span>
      <span class="meta-separator">•</span>
      <span class="meta-item">28h 40m uptime</span>
    </div>
  </div>
  
  <div class="command-center-right">
    <div class="quick-stats">
      <div class="quick-stat">
        <span class="quick-stat-value">1,221</span>
        <span class="quick-stat-label">requests</span>
      </div>
      <div class="quick-stat">
        <span class="quick-stat-value">847.3</span>
        <span class="quick-stat-unit">tok/s</span>
      </div>
    </div>
    
    <div class="command-actions">
      <button class="action-button action-secondary">
        <svg><!-- restart icon --></svg>
        Restart
      </button>
      <button class="action-button action-secondary">
        <svg><!-- unload icon --></svg>
        Unload
      </button>
    </div>
  </div>
</div>
```

**Styling:**
```css
.command-center {
  position: sticky;
  top: 0;
  z-index: 100;
  background: rgba(18, 18, 19, 0.85);
  backdrop-filter: blur(20px) saturate(180%);
  border-bottom: 1px solid var(--border-subtle);
  padding: 16px 32px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 24px;
  margin: -24px -24px 24px -24px;
}

.pulse-dot {
  width: 8px;
  height: 8px;
  border-radius: 50%;
  background: var(--accent-green);
  position: relative;
}

.pulse-dot::after {
  content: '';
  position: absolute;
  inset: -4px;
  border-radius: 50%;
  background: var(--accent-green);
  opacity: 0.4;
  animation: pulse 2s ease-in-out infinite;
}

@keyframes pulse {
  0%, 100% { transform: scale(1); opacity: 0.4; }
  50% { transform: scale(1.5); opacity: 0; }
}

.quick-stats {
  display: flex;
  gap: 24px;
  padding: 0 24px;
  border-left: 1px solid var(--border-subtle);
  border-right: 1px solid var(--border-subtle);
}

.quick-stat {
  display: flex;
  flex-direction: column;
  align-items: flex-end;
}

.quick-stat-value {
  font-family: var(--font-mono);
  font-size: 18px;
  font-weight: 600;
  color: var(--text-primary);
  font-variant-numeric: tabular-nums;
}

.quick-stat-label {
  font-size: 11px;
  color: var(--text-tertiary);
  text-transform: uppercase;
  letter-spacing: 0.05em;
}
```

### 5.2 Enhanced Stat Tiles

**Current:** Simple label + value  
**Problem:** Lacks context, trends, and visual interest

**Proposed:**
```html
<div class="stat-tile stat-tile-enhanced">
  <div class="stat-tile-header">
    <span class="stat-tile-label">Requests</span>
    <span class="stat-tile-trend stat-trend-up">
      <svg width="12" height="12"><!-- arrow up --></svg>
      +12%
    </span>
  </div>
  
  <div class="stat-tile-value">
    <span class="stat-number">1,221</span>
  </div>
  
  <div class="stat-tile-footer">
    <div class="stat-sparkline">
      <!-- Mini line chart showing last 10 samples -->
      <svg viewBox="0 0 100 30" class="sparkline-svg">
        <polyline points="0,25 10,20 20,22 30,15 40,18 50,10 60,12 70,8 80,10 90,5 100,7" 
                  fill="none" 
                  stroke="rgb(var(--accent-blue))" 
                  stroke-width="2"/>
      </svg>
    </div>
    <span class="stat-tile-context">last 5 min</span>
  </div>
</div>
```

**Styling:**
```css
.stat-tile-enhanced {
  background: linear-gradient(
    135deg,
    rgb(var(--surface-2)) 0%,
    rgb(var(--surface-3)) 100%
  );
  border: 1px solid var(--border-subtle);
  border-radius: 12px;
  padding: 20px;
  position: relative;
  overflow: hidden;
  transition: all 0.2s ease;
}

.stat-tile-enhanced:hover {
  border-color: var(--border-strong);
  transform: translateY(-2px);
  box-shadow: 0 8px 24px rgba(0, 0, 0, 0.4);
}

.stat-tile-enhanced::before {
  content: '';
  position: absolute;
  top: 0;
  left: 0;
  right: 0;
  height: 2px;
  background: linear-gradient(
    90deg,
    rgb(var(--accent-blue)),
    rgb(var(--accent-purple))
  );
  opacity: 0;
  transition: opacity 0.2s ease;
}

.stat-tile-enhanced:hover::before {
  opacity: 1;
}

.stat-tile-header {
  display: flex;
  justify-content: space-between;
  align-items: center;
  margin-bottom: 12px;
}

.stat-tile-label {
  font-size: 12px;
  font-weight: 500;
  color: var(--text-secondary);
}

.stat-tile-trend {
  display: flex;
  align-items: center;
  gap: 4px;
  font-size: 11px;
  font-weight: 600;
  padding: 4px 8px;
  border-radius: 6px;
}

.stat-trend-up {
  color: var(--accent-green);
  background: rgba(52, 199, 123, 0.1);
}

.stat-trend-down {
  color: var(--accent-red);
  background: rgba(255, 99, 99, 0.1);
}

.stat-tile-value {
  font-family: var(--font-mono);
  font-size: 32px;
  font-weight: 600;
  color: var(--text-primary);
  font-variant-numeric: tabular-nums;
  letter-spacing: -0.02em;
  margin-bottom: 12px;
}

.stat-tile-footer {
  display: flex;
  justify-content: space-between;
  align-items: flex-end;
  gap: 12px;
}

.stat-sparkline {
  flex: 1;
  height: 30px;
  opacity: 0.6;
}

.sparkline-svg {
  width: 100%;
  height: 100%;
}

.stat-tile-context {
  font-size: 11px;
  color: var(--text-tertiary);
  white-space: nowrap;
}
```

### 5.3 Memory Pressure Gauge (Enhanced)

**Current:** Basic progress bar  
**Proposed:** Multi-layer gauge with threshold markers

```html
<div class="memory-gauge-enhanced">
  <div class="gauge-header">
    <span class="gauge-label">Memory Pressure</span>
    <span class="gauge-status gauge-status-healthy">Healthy</span>
  </div>
  
  <div class="gauge-track-enhanced">
    <div class="gauge-segments">
      <!-- Background segments showing healthy/warning/critical zones -->
      <div class="gauge-segment gauge-segment-healthy" style="width: 70%"></div>
      <div class="gauge-segment gauge-segment-warning" style="width: 20%"></div>
      <div class="gauge-segment gauge-segment-critical" style="width: 10%"></div>
    </div>
    
    <div class="gauge-fill-enhanced" style="width: 45%">
      <div class="gauge-fill-glow"></div>
    </div>
    
    <div class="gauge-marker" style="left: 70%">
      <div class="gauge-marker-line"></div>
      <div class="gauge-marker-label">Warning</div>
    </div>
    
    <div class="gauge-marker" style="left: 90%">
      <div class="gauge-marker-line"></div>
      <div class="gauge-marker-label">Critical</div>
    </div>
  </div>
  
  <div class="gauge-footer">
    <span class="gauge-value">14.2 GB / 32 GB</span>
    <span class="gauge-percentage">45%</span>
  </div>
</div>
```

**Styling:**
```css
.gauge-track-enhanced {
  position: relative;
  height: 12px;
  background: rgb(var(--surface-3));
  border-radius: 6px;
  overflow: visible;
  margin: 16px 0;
}

.gauge-segments {
  position: absolute;
  inset: 0;
  display: flex;
  border-radius: 6px;
  overflow: hidden;
}

.gauge-segment-healthy {
  background: rgba(52, 199, 123, 0.15);
}

.gauge-segment-warning {
  background: rgba(255, 199, 0, 0.15);
}

.gauge-segment-critical {
  background: rgba(255, 99, 99, 0.15);
}

.gauge-fill-enhanced {
  position: absolute;
  top: 0;
  left: 0;
  height: 100%;
  background: linear-gradient(
    90deg,
    rgb(var(--accent-blue)),
    rgb(var(--accent-purple))
  );
  border-radius: 6px;
  transition: width 0.6s cubic-bezier(0.4, 0, 0.2, 1);
  box-shadow: 0 0 12px rgba(59, 130, 246, 0.4);
}

.gauge-fill-glow {
  position: absolute;
  inset: 0;
  background: linear-gradient(
    90deg,
    transparent,
    rgba(255, 255, 255, 0.3),
    transparent
  );
  animation: shimmer 2s infinite;
}

@keyframes shimmer {
  0% { transform: translateX(-100%); }
  100% { transform: translateX(100%); }
}

.gauge-marker {
  position: absolute;
  top: -8px;
  bottom: -8px;
  width: 2px;
  z-index: 10;
}

.gauge-marker-line {
  width: 100%;
  height: 100%;
  background: var(--border-strong);
}

.gauge-marker-label {
  position: absolute;
  top: -20px;
  left: 50%;
  transform: translateX(-50%);
  font-size: 10px;
  color: var(--text-tertiary);
  white-space: nowrap;
}
```

### 5.4 Usage Heatmap (Enhanced)

**Current:** Basic grid  
**Proposed:** Interactive heatmap with tooltips and better color scale

```html
<div class="heatmap-container">
  <div class="heatmap-header">
    <span class="heatmap-title">Token Usage Heatmap</span>
    <div class="heatmap-legend">
      <span class="legend-label">Low</span>
      <div class="legend-gradient"></div>
      <span class="legend-label">High</span>
    </div>
  </div>
  
  <div class="heatmap-grid">
    <!-- 7 days × 24 hours -->
    <div class="heatmap-cell heatmap-intensity-0" data-value="0" title="Mon 00:00 — 0 tokens"></div>
    <div class="heatmap-cell heatmap-intensity-3" data-value="15234" title="Mon 01:00 — 15.2K tokens"></div>
    <!-- ... -->
  </div>
  
  <div class="heatmap-axis">
    <div class="axis-label">Mon</div>
    <div class="axis-label">Tue</div>
    <!-- ... -->
  </div>
</div>
```

**Styling:**
```css
.heatmap-container {
  background: rgb(var(--surface-2));
  border: 1px solid var(--border-subtle);
  border-radius: 12px;
  padding: 20px;
}

.heatmap-grid {
  display: grid;
  grid-template-columns: repeat(24, 1fr);
  gap: 3px;
  margin: 16px 0;
}

.heatmap-cell {
  aspect-ratio: 1;
  border-radius: 3px;
  cursor: pointer;
  transition: all 0.15s ease;
  position: relative;
}

.heatmap-cell:hover {
  transform: scale(1.2);
  z-index: 10;
  box-shadow: 0 0 0 2px rgb(var(--accent-blue));
}

.heatmap-intensity-0 { background: rgb(var(--surface-3)); }
.heatmap-intensity-1 { background: rgba(59, 130, 246, 0.2); }
.heatmap-intensity-2 { background: rgba(59, 130, 246, 0.4); }
.heatmap-intensity-3 { background: rgba(59, 130, 246, 0.6); }
.heatmap-intensity-4 { background: rgba(59, 130, 246, 0.8); }
.heatmap-intensity-5 { background: rgb(var(--accent-blue)); }

.heatmap-legend {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 11px;
  color: var(--text-tertiary);
}

.legend-gradient {
  width: 100px;
  height: 8px;
  border-radius: 4px;
  background: linear-gradient(
    90deg,
    rgb(var(--surface-3)),
    rgba(59, 130, 246, 0.2),
    rgba(59, 130, 246, 0.4),
    rgba(59, 130, 246, 0.6),
    rgba(59, 130, 246, 0.8),
    rgb(var(--accent-blue))
  );
}
```

---

## 6. Data Visualization Concepts

### 6.1 Sparklines in Stat Tiles

Add mini line charts to show trends without taking up space:

```javascript
function renderSparkline(data, width = 100, height = 30) {
  const min = Math.min(...data);
  const max = Math.max(...data);
  const range = max - min || 1;
  
  const points = data.map((value, index) => {
    const x = (index / (data.length - 1)) * width;
    const y = height - ((value - min) / range) * height;
    return `${x},${y}`;
  }).join(' ');
  
  return `
    <svg viewBox="0 0 ${width} ${height}" class="sparkline-svg">
      <polyline 
        points="${points}" 
        fill="none" 
        stroke="rgb(var(--accent-blue))" 
        stroke-width="2"
        stroke-linecap="round"
        stroke-linejoin="round"
      />
    </svg>
  `;
}
```

### 6.2 Real-Time Throughput Graph

For the "Average Speed" section, replace static numbers with a live-updating line chart:

```html
<div class="throughput-chart">
  <div class="chart-header">
    <span class="chart-title">Throughput (5-min window)</span>
    <div class="chart-legend">
      <span class="legend-item">
        <span class="legend-dot" style="background: rgb(var(--accent-blue))"></span>
        Prefill
      </span>
      <span class="legend-item">
        <span class="legend-dot" style="background: rgb(var(--accent-green))"></span>
        Generation
      </span>
    </div>
  </div>
  
  <div class="chart-canvas">
    <canvas id="throughput-canvas" width="800" height="200"></canvas>
  </div>
</div>
```

**Implementation note:** Use Canvas API (no external libraries needed):
```javascript
function drawThroughputChart(ctx, prefillData, genData) {
  const width = ctx.canvas.width;
  const height = ctx.canvas.height;
  
  ctx.clearRect(0, 0, width, height);
  
  // Draw grid lines
  ctx.strokeStyle = 'rgba(255, 255, 255, 0.05)';
  ctx.lineWidth = 1;
  for (let i = 0; i <= 4; i++) {
    const y = (height / 4) * i;
    ctx.beginPath();
    ctx.moveTo(0, y);
    ctx.lineTo(width, y);
    ctx.stroke();
  }
  
  // Draw lines
  drawLine(ctx, prefillData, 'rgb(59, 130, 246)');
  drawLine(ctx, genData, 'rgb(52, 199, 123)');
}

function drawLine(ctx, data, color) {
  const width = ctx.canvas.width;
  const height = ctx.canvas.height;
  const max = Math.max(...data);
  
  ctx.strokeStyle = color;
  ctx.lineWidth = 2;
  ctx.beginPath();
  
  data.forEach((value, index) => {
    const x = (index / (data.length - 1)) * width;
    const y = height - (value / max) * height;
    
    if (index === 0) {
      ctx.moveTo(x, y);
    } else {
      ctx.lineTo(x, y);
    }
  });
  
  ctx.stroke();
}
```

### 6.3 Memory Breakdown Visualization

Replace the current list with a stacked bar or treemap:

```html
<div class="memory-visualization">
  <div class="memory-bar">
    <div class="memory-segment" style="width: 35%; background: rgb(59, 130, 246)" title="Model Weights: 11.2 GB"></div>
    <div class="memory-segment" style="width: 25%; background: rgb(175, 82, 222)" title="KV Cache: 8.0 GB"></div>
    <div class="memory-segment" style="width: 15%; background: rgb(52, 199, 123)" title="Runtime: 4.8 GB"></div>
    <div class="memory-segment" style="width: 10%; background: rgb(255, 199, 0)" title="Pipeline: 3.2 GB"></div>
    <div class="memory-segment" style="width: 15%; background: rgb(var(--surface-3))" title="Available: 4.8 GB"></div>
  </div>
  
  <div class="memory-legend">
    <div class="legend-item">
      <span class="legend-color" style="background: rgb(59, 130, 246)"></span>
      <span class="legend-text">Model Weights (11.2 GB)</span>
    </div>
    <!-- ... -->
  </div>
</div>
```

---

## 7. Motion & Interaction Design

### 7.1 Micro-interactions

**Button hover states:**
```css
.action-button {
  transition: all 0.15s cubic-bezier(0.4, 0, 0.2, 1);
}

.action-button:hover {
  transform: translateY(-1px);
  box-shadow: 0 4px 12px rgba(0, 0, 0, 0.3);
}

.action-button:active {
  transform: translateY(0);
}
```

**Card entrance animation:**
```css
@keyframes slideUp {
  from {
    opacity: 0;
    transform: translateY(20px);
  }
  to {
    opacity: 1;
    transform: translateY(0);
  }
}

.card {
  animation: slideUp 0.4s cubic-bezier(0.4, 0, 0.2, 1);
  animation-fill-mode: both;
}

.card:nth-child(1) { animation-delay: 0.05s; }
.card:nth-child(2) { animation-delay: 0.1s; }
.card:nth-child(3) { animation-delay: 0.15s; }
```

### 7.2 Data Update Animations

**Number counter animation:**
```javascript
function animateValue(element, start, end, duration = 500) {
  const range = end - start;
  const startTime = performance.now();
  
  function update(currentTime) {
    const elapsed = currentTime - startTime;
    const progress = Math.min(elapsed / duration, 1);
    
    // Easing function (ease-out)
    const easeOut = 1 - Math.pow(1 - progress, 3);
    const current = start + (range * easeOut);
    
    element.textContent = Math.round(current).toLocaleString();
    
    if (progress < 1) {
      requestAnimationFrame(update);
    }
  }
  
  requestAnimationFrame(update);
}
```

**Gauge fill animation:**
```css
.gauge-fill-enhanced {
  transition: width 0.6s cubic-bezier(0.4, 0, 0.2, 1);
}
```

### 7.3 Loading States

**Skeleton screens:**
```css
.skeleton {
  background: linear-gradient(
    90deg,
    rgb(var(--surface-3)) 25%,
    rgb(var(--surface-2)) 50%,
    rgb(var(--surface-3)) 75%
  );
  background-size: 200% 100%;
  animation: loading 1.5s ease-in-out infinite;
  border-radius: 4px;
}

@keyframes loading {
  0% { background-position: 200% 0; }
  100% { background-position: -200% 0; }
}
```

---

## 8. Navigation Enhancements

### 8.1 Improved Top Navigation

**Current:** Basic tabs with underline  
**Proposed:** More sophisticated with icons, badges, and better active states

```html
<nav class="nav-enhanced">
  <div class="nav-brand">
    <div class="brand-logo">
      <span class="pulse-dot"></span>
    </div>
    <span class="brand-name">Inference Cockpit</span>
  </div>
  
  <div class="nav-items">
    <a class="nav-item nav-item-active" href="#" data-view="dashboard">
      <svg class="nav-icon"><!-- grid icon --></svg>
      <span class="nav-label">Dashboard</span>
    </a>
    
    <a class="nav-item" href="#" data-view="logs">
      <svg class="nav-icon"><!-- document icon --></svg>
      <span class="nav-label">Logs</span>
      <span class="nav-badge nav-badge-warning">3</span>
    </a>
    
    <a class="nav-item" href="#" data-view="models">
      <svg class="nav-icon"><!-- box icon --></svg>
      <span class="nav-label">Models</span>
    </a>
    
    <a class="nav-item" href="#" data-view="bench">
      <svg class="nav-icon"><!-- lightning icon --></svg>
      <span class="nav-label">Bench</span>
    </a>
    
    <a class="nav-item" href="#" data-view="chat">
      <svg class="nav-icon"><!-- chat icon --></svg>
      <span class="nav-label">Chat</span>
    </a>
  </div>
  
  <div class="nav-actions">
    <button class="nav-action" title="Toggle theme">
      <svg class="nav-icon-sun"><!-- sun icon --></svg>
      <svg class="nav-icon-moon"><!-- moon icon --></svg>
    </button>
  </div>
</nav>
```

**Styling:**
```css
.nav-enhanced {
  position: sticky;
  top: 0;
  z-index: 100;
  background: rgba(18, 18, 19, 0.9);
  backdrop-filter: blur(20px) saturate(180%);
  border-bottom: 1px solid var(--border-subtle);
  padding: 0 32px;
  display: flex;
  align-items: center;
  gap: 32px;
  height: 56px;
}

.nav-item {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 8px 16px;
  border-radius: 8px;
  color: var(--text-secondary);
  text-decoration: none;
  font-size: 13px;
  font-weight: 500;
  transition: all 0.15s ease;
  position: relative;
}

.nav-item:hover {
  background: rgb(var(--surface-3));
  color: var(--text-primary);
}

.nav-item-active {
  background: rgb(var(--surface-3));
  color: var(--text-primary);
}

.nav-item-active::after {
  content: '';
  position: absolute;
  bottom: -1px;
  left: 16px;
  right: 16px;
  height: 2px;
  background: rgb(var(--accent-blue));
  border-radius: 2px 2px 0 0;
}

.nav-badge {
  padding: 2px 6px;
  border-radius: 10px;
  font-size: 10px;
  font-weight: 600;
  background: rgb(var(--accent-red));
  color: white;
}
```

---

## 9. Responsive Design Strategy

### Breakpoints
```css
/* Mobile first */
.container { padding: 0 16px; }

/* Tablet */
@media (min-width: 640px) {
  .container { padding: 0 24px; }
  .stat-grid { grid-template-columns: repeat(2, 1fr); }
}

/* Desktop */
@media (min-width: 1024px) {
  .container { padding: 0 32px; }
  .stat-grid { grid-template-columns: repeat(4, 1fr); }
  .dashboard-layout { grid-template-columns: 1fr 320px; }
}

/* Large desktop */
@media (min-width: 1440px) {
  .container { max-width: 1600px; }
}
```

### Mobile Optimizations
- Collapse sidebar into expandable drawer
- Stack stat tiles vertically (2-column on tablet)
- Simplify command center to essential actions only
- Use bottom navigation bar instead of top nav

---

## 10. Accessibility Improvements

### Color Contrast
- Ensure all text meets WCAG AA (4.5:1 for body, 3:1 for large text)
- Test dark mode contrast ratios
- Provide high-contrast mode option

### Focus States
```css
.action-button:focus-visible,
.nav-item:focus-visible {
  outline: 2px solid rgb(var(--accent-blue));
  outline-offset: 2px;
}
```

### Screen Reader Support
```html
<div class="stat-tile" role="status" aria-label="Requests: 1,221, up 12% from last period">
  <span class="stat-tile-label">Requests</span>
  <span class="stat-tile-value" aria-hidden="true">1,221</span>
  <span class="sr-only">1,221 requests, up 12%</span>
</div>
```

---

## 11. Implementation Priority

### Phase 1: Quick Wins (1-2 days)
1. ✅ Update color palette to cooler, more sophisticated grays
2. ✅ Add backdrop blur to navigation and command center
3. ✅ Implement pulse animation for status indicators
4. ✅ Add hover states and transitions to buttons
5. ✅ Refine typography hierarchy

### Phase 2: Component Enhancements (3-5 days)
1. ✅ Enhanced stat tiles with sparklines and trends
2. ✅ Improved memory gauge with threshold markers
3. ✅ Command center redesign
4. ✅ Navigation enhancements with badges
5. ✅ Better loading states (skeleton screens)

### Phase 3: Data Visualization (1 week)
1. ✅ Real-time throughput chart (Canvas API)
2. ✅ Interactive heatmap with tooltips
3. ✅ Memory breakdown visualization
4. ✅ Sparklines in all stat tiles

### Phase 4: Polish & Animation (ongoing)
1. ✅ Micro-interactions
2. ✅ Page transition animations
3. ✅ Data update animations
4. ✅ Accessibility audit and fixes

---

## 12. Technical Constraints & Solutions

### Constraint: Stdlib-only, no dependencies

**Challenge:** No Chart.js, D3, or other charting libraries

**Solutions:**
- Use Canvas API for custom charts (already in browser)
- SVG for sparklines and simple visualizations
- CSS for gauge bars, progress indicators
- Keep visualizations simple and focused

### Constraint: Single-file architecture

**Challenge:** All code in `dashboard.py`

**Solutions:**
- Inline CSS in `<style>` tags (already doing this)
- Inline JavaScript in `<script>` tags
- Use Python string templates for dynamic HTML
- Consider extracting CSS to separate file if it grows too large

### Constraint: No build step

**Challenge:** No Sass, TypeScript, or bundlers

**Solutions:**
- Use modern CSS features (CSS Grid, Flexbox, custom properties)
- Vanilla JavaScript (ES6+ features supported in modern browsers)
- Inline SVGs for icons (no icon font dependency)

---

## 13. Before & After Comparison

### Current Dashboard
- Functional but visually flat
- Generic card-based layout
- Limited color usage
- Basic typography
- No data visualization beyond numbers

### Proposed Dashboard
- Sophisticated "precision instrument" aesthetic
- Strategic use of depth and elevation
- Semantic color system with clear meaning
- Refined typography with numeric clarity
- Rich data visualization (sparklines, charts, heatmaps)
- Purposeful motion and micro-interactions
- Better information architecture

---

## 14. Success Metrics

### Qualitative
- Dashboard feels "professional" and "polished"
- Information is instantly scannable
- Visual hierarchy guides the eye naturally
- Interactions feel responsive and smooth

### Quantitative
- Reduced time to identify system issues
- Improved user confidence in monitoring
- Increased engagement with dashboard features
- Positive feedback from users

---

## 15. Next Steps

1. **Review this document** with stakeholders
2. **Prioritize improvements** based on impact and effort
3. **Create mockups** for key components (optional)
4. **Implement Phase 1** quick wins
5. **Gather feedback** and iterate
6. **Continue with Phase 2-4** based on priority

---

## Appendix: Code Examples

### Enhanced Card Component
```html
<div class="card card-modern">
  <div class="card-header-modern">
    <div class="card-header-left">
      <svg class="card-icon"><!-- icon --></svg>
      <h3 class="card-title">Memory Pressure</h3>
    </div>
    <div class="card-header-right">
      <span class="card-badge card-badge-healthy">Healthy</span>
    </div>
  </div>
  
  <div class="card-body-modern">
    <!-- Content -->
  </div>
</div>
```

### Utility Classes
```css
/* Spacing */
.mt-1 { margin-top: 8px; }
.mt-2 { margin-top: 16px; }
.mt-3 { margin-top: 24px; }

.mb-1 { margin-bottom: 8px; }
.mb-2 { margin-bottom: 16px; }
.mb-3 { margin-bottom: 24px; }

.p-1 { padding: 8px; }
.p-2 { padding: 16px; }
.p-3 { padding: 24px; }

/* Text */
.text-xs { font-size: 11px; }
.text-sm { font-size: 12px; }
.text-base { font-size: 13px; }
.text-md { font-size: 14px; }
.text-lg { font-size: 16px; }

.text-primary { color: rgb(var(--text-primary)); }
.text-secondary { color: rgb(var(--text-secondary)); }
.text-tertiary { color: rgb(var(--text-tertiary)); }

/* Flexbox */
.flex { display: flex; }
.flex-col { flex-direction: column; }
.items-center { align-items: center; }
.justify-between { justify-content: space-between; }
.gap-1 { gap: 8px; }
.gap-2 { gap: 16px; }
.gap-3 { gap: 24px; }
```

---

**Document Version:** 1.0  
**Last Updated:** 2026-12-12  
**Author:** Design Analysis for Inference Cockpit v0.3.0