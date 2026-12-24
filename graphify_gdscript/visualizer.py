"""Interactive HTML Visualizer Generator for Godot Knowledge Graph.

Outputs an interactive, dark-mode visualization (graph.html)
with real-time filtering, subsystem community filtering, readable labels,
god node highlights, and token reduction metrics.
"""
from __future__ import annotations

from collections import Counter
import html
import json
from pathlib import Path
from typing import Any, Dict, List, Tuple
import networkx as nx

# Pinned so a new vis-network major release cannot silently break the page; the
# integrity hash is the same file on both CDNs, tried in order.
VIS_NETWORK_URLS = [
    "https://unpkg.com/vis-network@9.1.9/standalone/umd/vis-network.min.js",
    "https://cdn.jsdelivr.net/npm/vis-network@9.1.9/standalone/umd/vis-network.min.js",
]
VIS_NETWORK_SRI = "sha384-yxKDWWf0wwdUj/gPeuL11czrnKFQROnLgY8ll7En9NYoXibgg3C6NK/UDHNtUgWJ"


def _script_json(value: Any) -> str:
    """JSON safe to inline in a <script> block (a "</script>" in a label cannot end it)."""
    return json.dumps(value).replace("</", "<\\/")


def _community_summaries(graph: nx.DiGraph, communities: Dict[int, List[str]],
                         community_labels: Dict[int, str]) -> Tuple[Dict[str, int], List[Dict[str, Any]]]:
    """Map every graph node to a community and list communities largest first."""
    node_to_comm: Dict[Any, int] = {}
    for cid, nids in communities.items():
        for nid in nids:
            node_to_comm[nid] = cid

    counts: Counter = Counter()
    for nid in graph.nodes:
        # Nodes omitted from ``communities`` join community 0, matching the old
        # node_to_comm.get(nid, 0) fallback.
        cid = node_to_comm.get(nid, 0)
        node_to_comm[nid] = cid
        counts[cid] += 1

    summaries = [
        {
            "id": cid,
            "name": community_labels.get(cid, f"Subsystem {cid}"),
            "size": size,
        }
        for cid, size in counts.items()
    ]
    summaries.sort(key=lambda item: (-item["size"], item["id"]))
    return {str(k): int(v) for k, v in node_to_comm.items()}, summaries


def generate_html_visualization(graph: nx.DiGraph, communities: Dict[int, List[str]],
                                community_labels: Dict[int, str],
                                token_stats: Dict[str, Any],
                                output_path: Path) -> None:
    """Generate standalone interactive graph.html.

    ``token_stats`` takes the builder stats; an optional ``query_tokens`` entry (the size
    of a typical graph query) drives the savings banner.
    """
    nodes_data = []
    node_to_comm, community_summaries = _community_summaries(graph, communities, community_labels)

    for nid in graph.nodes:
        data = graph.nodes[nid]
        cid = node_to_comm[nid]
        cname = community_labels.get(cid, f"Subsystem {cid}")
        kind = data.get("kind", "node")
        label = data.get("label", nid)

        # Color coding by Godot kind
        color = "#94a3b8"
        if "autoload" in kind or "singleton" in kind:
            color = "#f59e0b"  # Amber
        elif "class" in kind:
            color = "#38bdf8"  # Light blue
        elif "scene" in kind:
            color = "#10b981"  # Emerald green
        elif "signal" in kind:
            color = "#f97316"  # Orange
        elif "func" in kind or "handler" in kind:
            color = "#a855f7"  # Purple
        elif "export" in kind or "var" in kind:
            color = "#ec4899"  # Pink

        nodes_data.append({
            "id": nid,
            "label": label,
            "kind": kind,
            "color": color,
            "community_id": cid,
            "community_name": cname,
            "source_file": data.get("source_file", ""),
            "source_location": data.get("source_location", ""),
            "degree": graph.degree(nid),
        })

    edges_data = []
    for index, (src, tgt, edata) in enumerate(graph.edges(data=True)):
        rel = edata.get("relation", "relates_to")
        edges_data.append({
            "id": f"e{index}",
            "source": src,
            "target": tgt,
            "relation": rel,
            "weight": edata.get("weight", 1.0),
            "context": edata.get("context", ""),
            "confidence": edata.get("confidence", "EXTRACTED"),
        })

    raw_tokens = token_stats.get("estimated_raw_tokens", 85000)
    query_tokens = token_stats.get("query_tokens") or 1250
    saved_tokens = max(raw_tokens - query_tokens, 0)
    saved_pct = round((saved_tokens / max(raw_tokens, 1)) * 100, 1)

    community_items = "".join(
        f'<button type="button" class="community-item" '
        f'data-community-id="{html.escape(str(c["id"]), quote=True)}" '
        f'data-size="{c["size"]}">&bull; {html.escape(str(c["name"]))} '
        f'({c["size"]} nodes)</button>'
        for c in community_summaries
    )
    community_options = '<option value="">All communities ({} nodes)</option>'.format(len(nodes_data))
    community_options += "".join(
        f'<option value="{html.escape(str(c["id"]), quote=True)}">'
        f'{html.escape(str(c["name"]))} ({c["size"]} nodes)</option>'
        for c in community_summaries
    )

    replacements = {
        "__RAW_TOKENS__": f"{raw_tokens:,}",
        "__QUERY_TOKENS__": f"{query_tokens:,}",
        "__SAVED_PCT__": str(saved_pct),
        "__COMMUNITY_ITEMS__": community_items,
        "__COMMUNITY_OPTIONS__": community_options,
        "__NODES_JSON__": _script_json(nodes_data),
        "__EDGES_JSON__": _script_json(edges_data),
        "__VIS_URLS_JSON__": _script_json(VIS_NETWORK_URLS),
        "__VIS_SRI_JSON__": _script_json(VIS_NETWORK_SRI),
    }
    page = _TEMPLATE
    for token, value in replacements.items():
        page = page.replace(token, value)
    output_path.write_text(page, encoding="utf-8")


# Plain string (not an f-string) so the CSS and JavaScript braces stay readable;
# __PLACEHOLDERS__ are filled in by generate_html_visualization.
_TEMPLATE = """<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>Godot GDScript Knowledge Graph - Graphify</title>
    <style>
        :root {
            --bg-primary: #0f172a;
            --bg-secondary: #1e293b;
            --bg-card: rgba(15, 23, 42, 0.94);
            --border: #334155;
            --text-primary: #f8fafc;
            --text-secondary: #94a3b8;
            --accent: #38bdf8;
            --accent-glow: rgba(56, 189, 248, 0.25);
            --gold: #f59e0b;
            --emerald: #10b981;
        }
        * { box-sizing: border-box; margin: 0; padding: 0; }
        body {
            font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, "Helvetica Neue", Arial, sans-serif;
            background-color: var(--bg-primary);
            color: var(--text-primary);
            overflow: hidden;
            height: 100vh;
            display: flex;
            flex-direction: column;
        }
        header {
            background: var(--bg-secondary);
            border-bottom: 1px solid var(--border);
            padding: 12px 24px;
            display: flex;
            align-items: center;
            justify-content: space-between;
            gap: 16px;
            flex-wrap: wrap;
            z-index: 10;
        }
        .brand {
            display: flex;
            align-items: center;
            gap: 12px;
        }
        .brand-badge {
            background: linear-gradient(135deg, #478cbf, #38bdf8);
            color: white;
            font-weight: 800;
            padding: 4px 10px;
            border-radius: 6px;
            font-size: 13px;
            letter-spacing: 0.5px;
        }
        .brand-title {
            font-size: 18px;
            font-weight: 700;
        }
        .token-savings-badge {
            display: flex;
            align-items: center;
            gap: 16px;
            background: rgba(16, 185, 129, 0.12);
            border: 1px solid rgba(16, 185, 129, 0.4);
            padding: 6px 16px;
            border-radius: 9999px;
            font-size: 13px;
        }
        .stat-pill strong {
            color: #34d399;
        }
        /* The graph fills whatever space the header leaves. min-height: 0 and the
           absolutely positioned #network keep the canvas out of flex sizing: otherwise
           the canvas height feeds back into the container, which grows on every
           redraw and pushes the graph below the visible area. */
        .main-container {
            flex: 1;
            min-height: 0;
            position: relative;
            overflow: hidden;
        }
        #network {
            position: absolute;
            inset: 0;
            background: radial-gradient(circle at 50% 50%, #1e293b 0%, #0f172a 100%);
        }
        .status {
            position: absolute;
            left: 50%;
            top: 50%;
            transform: translate(-50%, -50%);
            max-width: 460px;
            padding: 14px 20px;
            border-radius: 10px;
            background: var(--bg-card);
            border: 1px solid var(--border);
            color: var(--text-secondary);
            font-size: 13px;
            line-height: 1.5;
            text-align: center;
            z-index: 15;
        }
        .status.error {
            color: #fecaca;
            border-color: #b91c1c;
        }
        .sidebar {
            position: absolute;
            top: 16px;
            left: 16px;
            width: 320px;
            max-height: calc(100% - 32px);
            background: var(--bg-card);
            backdrop-filter: blur(12px);
            border: 1px solid var(--border);
            border-radius: 12px;
            padding: 18px;
            display: flex;
            flex-direction: column;
            gap: 14px;
            z-index: 20;
            box-shadow: 0 10px 25px -5px rgba(0, 0, 0, 0.5);
            overflow-y: auto;
        }
        .search-input,
        .filter-select {
            width: 100%;
            background: #0f172a;
            border: 1px solid var(--border);
            border-radius: 8px;
            padding: 8px 12px;
            color: var(--text-primary);
            font-size: 13px;
            outline: none;
        }
        .filter-select {
            padding: 7px 10px;
            font-size: 12px;
            cursor: pointer;
        }
        .search-input:focus,
        .filter-select:focus {
            border-color: var(--accent);
            box-shadow: 0 0 0 2px var(--accent-glow);
        }
        .filter-field {
            display: flex;
            flex-direction: column;
            gap: 4px;
            font-size: 12px;
            color: var(--text-secondary);
            line-height: 1.35;
        }
        .filter-actions {
            display: flex;
            gap: 8px;
        }
        .filter-button {
            flex: 1;
            background: rgba(56, 189, 248, 0.12);
            border: 1px solid rgba(56, 189, 248, 0.35);
            color: var(--text-primary);
            border-radius: 8px;
            padding: 7px 10px;
            font-size: 12px;
            cursor: pointer;
        }
        .filter-button:hover {
            border-color: var(--accent);
            background: rgba(56, 189, 248, 0.2);
        }
        .filter-summary {
            font-size: 11px;
            color: var(--text-secondary);
            line-height: 1.45;
        }
        .legend {
            display: grid;
            grid-template-columns: 1fr 1fr;
            gap: 8px;
            font-size: 12px;
            margin-top: 4px;
        }
        .legend-item {
            display: flex;
            align-items: center;
            gap: 8px;
        }
        .legend-dot {
            width: 10px;
            height: 10px;
            border-radius: 50%;
        }
        .community-item {
            padding: 4px 8px;
            background: rgba(255, 255, 255, 0.05);
            border: 1px solid transparent;
            border-radius: 4px;
            color: inherit;
            font: inherit;
            text-align: left;
            cursor: pointer;
        }
        .community-item:hover {
            border-color: rgba(56, 189, 248, 0.5);
        }
        .community-item.active {
            border-color: var(--accent);
            background: rgba(56, 189, 248, 0.16);
        }
        .community-item.hidden {
            display: none;
        }
        .inspector {
            position: absolute;
            top: 16px;
            right: 16px;
            width: 340px;
            max-height: calc(100% - 32px);
            overflow-y: auto;
            background: var(--bg-card);
            backdrop-filter: blur(12px);
            border: 1px solid var(--border);
            border-radius: 12px;
            padding: 18px;
            z-index: 20;
            display: none;
            box-shadow: 0 10px 25px -5px rgba(0, 0, 0, 0.5);
        }
        .inspector-title {
            font-size: 16px;
            font-weight: 700;
            color: var(--accent);
            word-break: break-all;
            margin-bottom: 8px;
        }
        .inspector-meta {
            font-size: 12px;
            color: var(--text-secondary);
            margin-bottom: 12px;
            line-height: 1.5;
            word-break: break-all;
        }
        .inspector-connections {
            font-size: 12px;
            border-top: 1px solid var(--border);
            padding-top: 10px;
            max-height: 250px;
            overflow-y: auto;
        }
        div.vis-tooltip {
            background: var(--bg-secondary) !important;
            color: var(--text-primary) !important;
            border: 1px solid var(--border) !important;
            border-radius: 6px !important;
            padding: 6px 8px !important;
            font-family: inherit !important;
            font-size: 12px !important;
            white-space: normal !important;
            max-width: 360px !important;
        }
        @media (max-width: 720px) {
            .sidebar { width: auto; right: 16px; max-height: 40%; }
            .inspector { width: auto; left: 16px; top: auto; bottom: 16px; max-height: 45%; }
        }
    </style>
</head>
<body>
    <header>
        <div class="brand">
            <span class="brand-badge">GODOT 4</span>
            <span class="brand-title">Graphify GDScript Architecture Graph</span>
        </div>
        <div class="token-savings-badge">
            <span class="stat-pill">Project Raw Tokens: <strong>~__RAW_TOKENS__</strong></span>
            <span>&rarr;</span>
            <span class="stat-pill">Target Context: <strong>~__QUERY_TOKENS__</strong></span>
            <span class="stat-pill">Token Reduction: <strong>__SAVED_PCT__% SAVED</strong></span>
        </div>
    </header>

    <div class="main-container">
        <div id="network"></div>
        <div id="status" class="status">Loading graph&hellip;</div>

        <div class="sidebar">
            <h3 style="font-size: 14px; font-weight: 700; text-transform: uppercase; letter-spacing: 0.5px; color: var(--text-secondary);">Controls &amp; Filters</h3>
            <input type="text" id="searchInput" class="search-input" placeholder="Search classes, signals, scenes, methods...">

            <div class="filter-field">
                <label for="communitySelect">Show only community</label>
                <select id="communitySelect" class="filter-select">
                    __COMMUNITY_OPTIONS__
                </select>
            </div>
            <div class="filter-field">
                <label for="minCommunitySize">Hide communities smaller than (nodes)</label>
                <input type="number" id="minCommunitySize" class="search-input" min="1" step="1" value="1" inputmode="numeric">
            </div>
            <div class="filter-field">
                <label for="labelMode">Node labels</label>
                <select id="labelMode" class="filter-select">
                    <option value="auto" selected>Auto (zoomed in, avoid overlap)</option>
                    <option value="all">All nodes (may overlap)</option>
                    <option value="none">On hover / selected only</option>
                </select>
            </div>
            <div class="filter-actions">
                <button type="button" id="resetFilters" class="filter-button">Reset filters</button>
                <button type="button" id="fitView" class="filter-button">Fit view</button>
            </div>
            <div id="filterSummary" class="filter-summary"></div>

            <h4 style="font-size: 13px; font-weight: 600; margin-top: 6px;">Entity Color Legend</h4>
            <div class="legend">
                <div class="legend-item"><span class="legend-dot" style="background:#f59e0b;"></span> Autoload</div>
                <div class="legend-item"><span class="legend-dot" style="background:#38bdf8;"></span> Class</div>
                <div class="legend-item"><span class="legend-dot" style="background:#10b981;"></span> Scene</div>
                <div class="legend-item"><span class="legend-dot" style="background:#f97316;"></span> Signal</div>
                <div class="legend-item"><span class="legend-dot" style="background:#a855f7;"></span> Method</div>
                <div class="legend-item"><span class="legend-dot" style="background:#ec4899;"></span> Property</div>
            </div>

            <h4 style="font-size: 13px; font-weight: 600; margin-top: 10px;">Subsystem Communities</h4>
            <div id="communityList" style="font-size: 12px; display: flex; flex-direction: column; gap: 6px;">
                __COMMUNITY_ITEMS__
            </div>
        </div>

        <div id="inspector" class="inspector">
            <div id="inspectorTitle" class="inspector-title">Node Info</div>
            <div id="inspectorMeta" class="inspector-meta"></div>
            <div class="inspector-connections">
                <strong>Active Edges:</strong>
                <ul id="inspectorEdges" style="list-style: none; margin-top: 6px;"></ul>
            </div>
        </div>
    </div>

    <script>
        const nodesData = __NODES_JSON__;
        const edgesData = __EDGES_JSON__;
        const VIS_URLS = __VIS_URLS_JSON__;
        const VIS_SRI = __VIS_SRI_JSON__;

        // <testable>
        // Pure helpers kept free of DOM/vis-network references so tests can run them
        // under Node.js and assert the filtering and label-packing contracts.
        function communitySizesFromNodes(nodes) {
            const sizes = {};
            for (const node of nodes) {
                const cid = String(node.community_id);
                sizes[cid] = (sizes[cid] || 0) + 1;
            }
            return sizes;
        }

        function visibleCommunityIds(sizes, minSize) {
            const threshold = Math.max(1, Number(minSize) || 1);
            return Object.keys(sizes)
                .filter(cid => sizes[cid] >= threshold)
                .sort((a, b) => (sizes[b] - sizes[a]) || (Number(a) - Number(b)));
        }

        function computeVisibleNodeIds(nodes, filters) {
            const query = String(filters.query || '').trim().toLowerCase();
            const selected = filters.selectedCommunity === null || filters.selectedCommunity === undefined
                ? '' : String(filters.selectedCommunity);
            const minSize = Math.max(1, Number(filters.minCommunitySize) || 1);
            const sizes = filters.communitySizes || {};
            const visible = [];
            for (const node of nodes) {
                if (query) {
                    const label = String(node.label || '').toLowerCase();
                    const kind = String(node.kind || '').toLowerCase();
                    if (!label.includes(query) && !kind.includes(query)) continue;
                }
                const cid = String(node.community_id);
                if ((sizes[cid] || 0) < minSize) continue;
                if (selected !== '' && cid !== selected) continue;
                visible.push(node.id);
            }
            return visible;
        }

        function rectsOverlap(a, b, padding) {
            const pad = padding == null ? 0 : padding;
            return a.left < b.left + b.width + pad &&
                b.left < a.left + a.width + pad &&
                a.top < b.top + b.height + pad &&
                b.top < a.top + a.height + pad;
        }

        function selectNonOverlappingLabels(candidates, padding) {
            const pad = padding == null ? 2 : padding;
            const sorted = candidates.slice().sort((a, b) => {
                const pa = Number(a.priority) || 0;
                const pb = Number(b.priority) || 0;
                if (pb !== pa) return pb - pa;
                return String(a.id).localeCompare(String(b.id));
            });
            const accepted = [];
            const ids = [];
            for (const candidate of sorted) {
                if (!(candidate.width > 0) || !(candidate.height > 0)) continue;
                if (accepted.some(rect => rectsOverlap(rect, candidate, pad))) continue;
                accepted.push(candidate);
                ids.push(candidate.id);
            }
            return ids;
        }
        // </testable>

        const statusBox = document.getElementById('status');
        function setStatus(text, isError) {
            statusBox.textContent = text;
            statusBox.classList.toggle('error', !!isError);
            statusBox.style.display = text ? 'block' : 'none';
        }

        function escapeHtml(value) {
            return String(value).replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
        }

        // Load vis-network from the first CDN that answers; say so plainly if none does.
        function loadVis(index) {
            if (index >= VIS_URLS.length) {
                setStatus('Could not load the graph library (vis-network) from unpkg.com or cdn.jsdelivr.net. ' +
                    'graph.html needs internet access to draw the graph; graph.json and GRAPH_REPORT.md ' +
                    'next to this file hold the same data.', true);
                return;
            }
            const script = document.createElement('script');
            script.src = VIS_URLS[index];
            script.integrity = VIS_SRI;
            script.crossOrigin = 'anonymous';
            script.onload = () => (typeof vis !== 'undefined' ? initGraph() : loadVis(index + 1));
            script.onerror = () => loadVis(index + 1);
            document.head.appendChild(script);
        }

        function initGraph() {
            if (!nodesData.length) {
                setStatus('The graph is empty: no Godot files were found when it was built.', true);
                return;
            }
            const labelById = new Map(nodesData.map(n => [n.id, n.label]));
            const nodeById = new Map(nodesData.map(n => [n.id, n]));
            const communitySizes = communitySizesFromNodes(nodesData);
            const communityInfo = new Map();
            for (const n of nodesData) {
                const cid = String(n.community_id);
                const info = communityInfo.get(cid) || { id: cid, name: n.community_name || ('Subsystem ' + cid), size: 0 };
                info.size += 1;
                communityInfo.set(cid, info);
            }
            const communities = Array.from(communityInfo.values())
                .sort((a, b) => (b.size - a.size) || (Number(a.id) - Number(b.id)));

            const nodeRadius = new Map(nodesData.map(n => [n.id, Math.max(14, Math.min(32, 14 + n.degree * 2))]));
            const nodeShape = new Map(nodesData.map(n => [n.id, n.kind === 'autoload_singleton' ? 'hexagon' : (n.kind === 'scene' ? 'box' : 'dot')]));

            // Node labels start empty. refreshLabels() only turns a label on when it
            // fits without overlapping another label, or when the node is hovered/selected.
            const nodes = new vis.DataSet(nodesData.map(n => ({
                id: n.id,
                label: '',
                title: n.label,
                color: { background: n.color, border: '#ffffff', highlight: { background: '#ffffff', border: n.color } },
                shape: nodeShape.get(n.id),
                size: nodeRadius.get(n.id),
                font: { color: '#f8fafc', size: 12, face: 'Arial', strokeWidth: 3, strokeColor: '#0f172a' },
                data: n
            })));

            // Edge labels are also hidden until an edge is hovered; showing 30k
            // relation labels at once makes the graph unreadable.
            const edges = new vis.DataSet(edgesData.map(e => ({
                id: e.id,
                from: e.source,
                to: e.target,
                label: '',
                arrows: 'to',
                color: { color: '#475569', highlight: '#38bdf8' },
                font: { color: '#e2e8f0', size: 11, face: 'Arial', align: 'middle', strokeWidth: 3, strokeColor: '#0f172a' },
                smooth: { type: 'continuous' }
            })));
            const edgeRelation = new Map(edgesData.map(e => [e.id, e.relation]));

            const container = document.getElementById('network');
            const options = {
                nodes: {
                    borderWidth: 1,
                    scaling: { label: { drawThreshold: 0 } }
                },
                edges: { arrows: { to: { enabled: true, scaleFactor: 0.7 } } },
                physics: {
                    stabilization: { enabled: true, iterations: 400, updateInterval: 25 },
                    barnesHut: { gravitationalConstant: -3000, springLength: 95 }
                },
                interaction: { hover: true, tooltipDelay: 100 }
            };

            setStatus('Laying out ' + nodesData.length + ' nodes…');
            const network = new vis.Network(container, { nodes: nodes, edges: edges }, options);
            window.network = network;

            const searchInput = document.getElementById('searchInput');
            const communitySelect = document.getElementById('communitySelect');
            const minSizeInput = document.getElementById('minCommunitySize');
            const labelModeSelect = document.getElementById('labelMode');
            const communityList = document.getElementById('communityList');
            const filterSummary = document.getElementById('filterSummary');
            const communityButtons = Array.from(communityList.querySelectorAll('.community-item'));

            const state = {
                visibleIds: new Set(nodesData.map(n => n.id)),
                hiddenById: new Map(nodesData.map(n => [n.id, false])),
                hoveredNodeId: null,
                shownLabelIds: new Set(),
            };
            const appliedLabels = new Map();
            const labelWidths = new Map();

            const measureContext = document.createElement('canvas').getContext('2d');
            measureContext.font = '12px Arial';
            function measureLabel(label) {
                let width = labelWidths.get(label);
                if (width === undefined) {
                    width = measureContext.measureText(label).width;
                    labelWidths.set(label, width);
                }
                return width;
            }

            function readMinSize() {
                const value = parseInt(minSizeInput.value, 10);
                return Number.isFinite(value) && value >= 1 ? value : 1;
            }

            function rebuildCommunityOptions(minSize) {
                const current = communitySelect.value;
                const visible = communities.filter(c => c.size >= minSize);
                const rows = ['<option value="">All communities (' + nodesData.length + ' nodes)</option>'];
                for (const c of visible) {
                    rows.push('<option value="' + escapeHtml(c.id) + '">' +
                        escapeHtml(c.name) + ' (' + c.size + ' nodes)</option>');
                }
                communitySelect.innerHTML = rows.join('');
                communitySelect.value = visible.some(c => c.id === current) ? current : '';
            }

            function syncCommunityList(minSize, selected) {
                for (const button of communityButtons) {
                    const size = Number(button.dataset.size) || 0;
                    button.classList.toggle('hidden', size < minSize);
                    button.classList.toggle('active', button.dataset.communityId === selected);
                }
            }

            let lastMinSize = null;
            let filterTimer = null;
            let pendingFit = false;
            function scheduleFilterApply(fit) {
                if (fit) pendingFit = true;
                if (filterTimer !== null) clearTimeout(filterTimer);
                filterTimer = setTimeout(() => {
                    filterTimer = null;
                    const shouldFit = pendingFit;
                    pendingFit = false;
                    applyFilters(shouldFit);
                }, 80);
            }

            function applyFilters(fit) {
                const minSize = readMinSize();
                if (lastMinSize !== minSize) {
                    lastMinSize = minSize;
                    rebuildCommunityOptions(minSize);
                }
                const selected = communitySelect.value;
                const query = searchInput.value;
                const visible = computeVisibleNodeIds(nodesData, {
                    query: query,
                    selectedCommunity: selected,
                    minCommunitySize: minSize,
                    communitySizes: communitySizes,
                });
                const visibleSet = new Set(visible);
                state.visibleIds = visibleSet;
                if (state.hoveredNodeId && !visibleSet.has(state.hoveredNodeId)) {
                    state.hoveredNodeId = null;
                }
                const changes = [];
                for (const n of nodesData) {
                    const shouldHide = !visibleSet.has(n.id);
                    if (state.hiddenById.get(n.id) !== shouldHide) {
                        state.hiddenById.set(n.id, shouldHide);
                        changes.push({ id: n.id, hidden: shouldHide });
                    }
                }
                if (changes.length) nodes.update(changes);
                syncCommunityList(minSize, selected);

                const visibleCommunities = communities.filter(c => c.size >= minSize);
                let summary = 'Showing ' + visibleSet.size + ' of ' + nodesData.length + ' nodes';
                if (selected) {
                    const info = communities.find(c => c.id === selected);
                    summary += ' · community: ' + (info ? info.name : selected);
                } else {
                    summary += ' · ' + visibleCommunities.length + ' of ' + communities.length +
                        ' communities (size ≥ ' + minSize + ' nodes)';
                }
                filterSummary.textContent = summary;

                if (fit) {
                    if (visibleSet.size && visibleSet.size < nodesData.length) {
                        network.fit({ nodes: Array.from(visibleSet) });
                    } else {
                        network.fit();
                    }
                }
                scheduleLabelRefresh();
            }

            function fitVisible() {
                const ids = Array.from(state.visibleIds);
                if (ids.length && ids.length < nodesData.length) {
                    network.fit({ nodes: ids });
                } else {
                    network.fit();
                }
                scheduleLabelRefresh(80);
            }

            function labelBox(id, point, scale) {
                const label = labelById.get(id) || '';
                const fontFactor = Math.min(scale, 30 / 12);
                const width = measureLabel(label) * fontFactor + 6;
                const height = 18 * fontFactor;
                if (nodeShape.get(id) === 'box') {
                    return { left: point.x - width / 2, top: point.y - height / 2, width: width, height: height };
                }
                const top = point.y + nodeRadius.get(id) * scale + 2;
                return { left: point.x - width / 2, top: top, width: width, height: height };
            }

            let labelTimer = null;
            function scheduleLabelRefresh(delay) {
                if (labelTimer !== null) clearTimeout(labelTimer);
                labelTimer = setTimeout(() => {
                    labelTimer = null;
                    refreshLabels();
                }, delay == null ? 50 : delay);
            }

            function refreshLabels() {
                const mode = labelModeSelect.value;
                const scale = network.getScale() || 1;
                const viewW = container.clientWidth;
                const viewH = container.clientHeight;
                const forced = new Set(network.getSelectedNodes().map(String));
                if (state.hoveredNodeId && state.visibleIds.has(state.hoveredNodeId)) {
                    forced.add(state.hoveredNodeId);
                }

                const desired = new Set();
                if (mode === 'all') {
                    for (const id of state.visibleIds) desired.add(id);
                } else if (mode === 'auto' && scale * 12 >= 10) {
                    // Only label nodes when text is actually readable and the label
                    // rectangle does not collide with one already chosen.
                    const positions = network.getPositions();
                    const candidates = [];
                    for (const id of state.visibleIds) {
                        const node = nodeById.get(id);
                        if (!node) continue;
                        const pos = positions[id];
                        if (!pos) continue;
                        const point = network.canvasToDOM(pos);
                        const box = labelBox(id, point, scale);
                        const isForced = forced.has(id);
                        if (!isForced && (box.left + box.width < 0 || box.left > viewW ||
                                          box.top + box.height < 0 || box.top > viewH)) {
                            continue;
                        }
                        candidates.push({
                            id: id,
                            left: box.left,
                            top: box.top,
                            width: box.width,
                            height: box.height,
                            priority: isForced ? 1e9 : (node.degree || 0),
                        });
                    }
                    for (const id of selectNonOverlappingLabels(candidates, 2)) desired.add(id);
                }
                for (const id of forced) {
                    if (state.visibleIds.has(id)) desired.add(id);
                }

                const changes = [];
                for (const id of state.shownLabelIds) {
                    if (!desired.has(id)) {
                        appliedLabels.delete(id);
                        changes.push({ id: id, label: '' });
                    }
                }
                for (const id of desired) {
                    const label = labelById.get(id) || '';
                    if (!state.shownLabelIds.has(id) || appliedLabels.get(id) !== label) {
                        appliedLabels.set(id, label);
                        changes.push({ id: id, label: label });
                    }
                }
                state.shownLabelIds = desired;
                if (changes.length) nodes.update(changes);
            }

            network.on('stabilizationProgress', p => {
                setStatus('Laying out ' + nodesData.length + ' nodes… ' + Math.round(100 * p.iterations / p.total) + '%');
            });
            network.once('stabilizationIterationsDone', () => {
                // Freeze the layout once it settles: keeps large graphs from burning CPU.
                network.setOptions({ physics: { enabled: false } });
                network.fit();
                setStatus('');
                scheduleLabelRefresh(0);
            });

            network.on('hoverNode', p => {
                state.hoveredNodeId = String(p.node);
                scheduleLabelRefresh(20);
            });
            network.on('blurNode', p => {
                if (state.hoveredNodeId === String(p.node)) {
                    state.hoveredNodeId = null;
                    scheduleLabelRefresh(20);
                }
            });
            network.on('selectNode', () => scheduleLabelRefresh(20));
            network.on('deselectNode', () => scheduleLabelRefresh(20));
            network.on('zoom', () => scheduleLabelRefresh(80));
            network.on('dragEnd', () => scheduleLabelRefresh(80));
            network.on('resize', () => scheduleLabelRefresh(80));

            network.on('hoverEdge', p => {
                edges.update({ id: p.edge, label: edgeRelation.get(p.edge) || '' });
            });
            network.on('blurEdge', p => {
                edges.update({ id: p.edge, label: '' });
            });

            // Click inspector
            network.on('click', function(params) {
                const inspector = document.getElementById('inspector');
                if (params.nodes.length === 0) {
                    inspector.style.display = 'none';
                    return;
                }
                const nodeId = params.nodes[0];
                const nodeItem = nodeById.get(nodeId);
                if (!nodeItem) return;
                document.getElementById('inspectorTitle').textContent = nodeItem.label;
                document.getElementById('inspectorMeta').innerHTML =
                    '<strong>Kind:</strong> ' + escapeHtml(nodeItem.kind) + '<br>' +
                    '<strong>Subsystem:</strong> ' + escapeHtml(nodeItem.community_name) + '<br>' +
                    '<strong>Source:</strong> ' + escapeHtml(nodeItem.source_file) + ' (' + escapeHtml(nodeItem.source_location) + ')<br>' +
                    '<strong>Total Connections:</strong> ' + nodeItem.degree;

                const connected = edgesData.filter(e => e.source === nodeId || e.target === nodeId);
                document.getElementById('inspectorEdges').innerHTML = connected.map(e => {
                    const outgoing = e.source === nodeId;
                    const other = labelById.get(outgoing ? e.target : e.source) || (outgoing ? e.target : e.source);
                    return '<li style="padding: 2px 0;">' + (outgoing ? '&rarr;' : '&larr;') +
                        ' <strong>' + escapeHtml(e.relation) + '</strong> ' + escapeHtml(other) + '</li>';
                }).join('');
                inspector.style.display = 'block';
            });

            searchInput.addEventListener('input', () => scheduleFilterApply(false));
            communitySelect.addEventListener('change', () => scheduleFilterApply(true));
            minSizeInput.addEventListener('input', () => scheduleFilterApply(false));
            minSizeInput.addEventListener('change', () => {
                minSizeInput.value = String(readMinSize());
                scheduleFilterApply(false);
            });
            labelModeSelect.addEventListener('change', () => scheduleLabelRefresh(0));
            document.getElementById('resetFilters').addEventListener('click', () => {
                searchInput.value = '';
                minSizeInput.value = '1';
                communitySelect.value = '';
                labelModeSelect.value = 'auto';
                lastMinSize = null;
                scheduleFilterApply(true);
                scheduleLabelRefresh(0);
            });
            document.getElementById('fitView').addEventListener('click', fitVisible);
            for (const button of communityButtons) {
                button.addEventListener('click', () => {
                    const cid = button.dataset.communityId;
                    communitySelect.value = cid;
                    if (communitySelect.value !== cid) return;
                    scheduleFilterApply(true);
                });
            }

            applyFilters(false);
        }

        loadVis(0);
    </script>
</body>
</html>"""
