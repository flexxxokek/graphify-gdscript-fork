"""Run the visualizer's pure JavaScript helpers under Node.js.

The filtering and label-collision logic lives in graph.html, so these tests extract
the marked `<testable>` block from a generated page and execute it directly.
"""
import re
import shutil
import subprocess

import networkx as nx
import pytest

from graphify_gdscript.visualizer import generate_html_visualization


def _testable_js(tmp_path):
    graph = nx.DiGraph()
    graph.add_node("a", label="Player", kind="class")
    out = tmp_path / "graph.html"
    generate_html_visualization(
        graph, {0: ["a"]}, {0: "Core"},
        {"estimated_raw_tokens": 1000, "query_tokens": 100}, out,
    )
    page = out.read_text(encoding="utf-8")
    match = re.search(r"// <testable>\n(.*?)\n\s*// </testable>", page, re.S)
    assert match, "the testable JS block marker is missing from graph.html"
    return match.group(1)


@pytest.mark.skipif(shutil.which("node") is None, reason="Node.js is required to execute the visualizer helpers")
def test_filter_and_label_helpers(tmp_path):
    script = _testable_js(tmp_path) + """
const assert = require('node:assert/strict');

const nodes = [
  { id: 'a', label: 'Player', kind: 'class', community_id: 0 },
  { id: 'b', label: 'Player.take_damage', kind: 'function', community_id: 0 },
  { id: 'c', label: 'Tiny', kind: 'class', community_id: 1 },
  { id: 'd', label: 'Enemy', kind: 'class', community_id: 2 },
  { id: 'e', label: 'Enemy.hit', kind: 'function', community_id: 2 },
];
const sizes = communitySizesFromNodes(nodes);
assert.deepEqual(sizes, { 0: 2, 1: 1, 2: 2 });
assert.deepEqual(visibleCommunityIds(sizes, 2), ['0', '2']);
assert.deepEqual(visibleCommunityIds(sizes, 1), ['0', '2', '1']);

const visible = (filters) => computeVisibleNodeIds(nodes, Object.assign({
  query: '', selectedCommunity: '', minCommunitySize: 1, communitySizes: sizes,
}, filters));
assert.deepEqual(visible({ minCommunitySize: 2 }), ['a', 'b', 'd', 'e']);
assert.deepEqual(visible({ query: 'player' }), ['a', 'b']);
assert.deepEqual(visible({ query: 'hit' }), ['e']);
assert.deepEqual(visible({ selectedCommunity: '2', minCommunitySize: 2 }), ['d', 'e']);
assert.deepEqual(visible({ selectedCommunity: '1', minCommunitySize: 2 }), []);
assert.deepEqual(visible({ selectedCommunity: '1', minCommunitySize: 1 }), ['c']);
// A search query narrows a selected community as well.
assert.deepEqual(visible({ selectedCommunity: '2', query: 'enemy' }), ['d', 'e']);
assert.deepEqual(visible({ selectedCommunity: '2', query: 'player' }), []);
assert.deepEqual(visible({ query: 'nope' }), []);

const rect = (left, top, width, height) => ({ left, top, width, height });
assert.equal(rectsOverlap(rect(0, 0, 10, 10), rect(9, 0, 10, 10), 2), true);
assert.equal(rectsOverlap(rect(0, 0, 10, 10), rect(11, 0, 10, 10), 2), true);
assert.equal(rectsOverlap(rect(0, 0, 10, 10), rect(12, 0, 10, 10), 2), false);
assert.equal(rectsOverlap(rect(0, 0, 10, 10), rect(0, 11, 10, 10), 2), true);
assert.equal(rectsOverlap(rect(0, 0, 10, 10), rect(0, 12, 10, 10), 2), false);

const picked = selectNonOverlappingLabels([
  { id: 'low', left: 0, top: 0, width: 50, height: 18, priority: 1 },
  { id: 'high', left: 10, top: 0, width: 50, height: 18, priority: 10 },
  { id: 'right', left: 80, top: 0, width: 50, height: 18, priority: 5 },
  { id: 'below', left: 10, top: 20, width: 50, height: 18, priority: 4 },
  { id: 'zero', left: 0, top: 100, width: 0, height: 18, priority: 100 },
], 2);
assert.deepEqual(picked, ['high', 'right', 'below']);

// A hovered/selected node wins over a higher-degree node it overlaps.
const forced = selectNonOverlappingLabels([
  { id: 'hub', left: 0, top: 0, width: 60, height: 18, priority: 50 },
  { id: 'hover', left: 20, top: 0, width: 60, height: 18, priority: 1e9 },
], 2);
assert.deepEqual(forced, ['hover']);

console.log('visualizer helpers OK');
"""
    result = subprocess.run(
        ["node", "-"], input=script, capture_output=True, text=True, timeout=30,
    )
    assert result.returncode == 0, result.stderr
    assert "visualizer helpers OK" in result.stdout
