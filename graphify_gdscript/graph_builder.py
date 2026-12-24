"""Godot Knowledge Graph Builder.

Scans Godot project roots, runs extractors across .gd, .tscn, project.godot, .tres,
and resolves cross-file references, autoloads, signal connections, and scene hierarchies.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple
import networkx as nx

from graphify_gdscript.extractors.gdscript import extract_gdscript, make_id, normalize_id
from graphify_gdscript.extractors.tscn import extract_tscn
from graphify_gdscript.extractors.project_godot import extract_project_godot
from graphify_gdscript.extractors.tres import extract_tres

# Directories that never contain project sources but can be huge.
IGNORED_DIRS = {"graphify-out", "build", "node_modules", "__pycache__", "venv", "env"}


def _is_reference_kind(kind: str) -> bool:
    """Placeholder nodes created where a symbol is *used* rather than defined."""
    return kind.endswith("_ref") or kind == "external_call"


class GodotGraphBuilder:
    def __init__(self, project_path: str | Path):
        self.project_path = Path(project_path).resolve()
        self.nodes: Dict[str, dict] = {}
        self.edges: List[dict] = []
        self.graph = nx.DiGraph()
        
        # Cross-file registries
        self.classes_by_name: Dict[str, str] = {}         # class_name -> class_nid
        self.files_by_res_path: Dict[str, str] = {}       # res://... -> file_nid
        self.source_path_by_res_path: Dict[str, str] = {}  # res://... -> absolute .gd path
        self.autoloads: Dict[str, dict] = {}              # name -> {path, nid}
        self.signals_by_name: Dict[str, List[str]] = {}   # signal_name -> [sig_nids]
        self.signals_by_key: Dict[Tuple[str, str, str], List[str]] = {}  # (file, owner_class, sig_name) -> [nids]
        self.signals_by_file: Dict[Tuple[str, str], List[str]] = {}      # (file, sig_name) -> [nids]
        self.top_class_by_file: Dict[str, str] = {}       # .gd file -> top-level class name
        self.scenes_by_res_path: Dict[str, str] = {}      # res://... -> scene_nid

        # Token analysis
        self.total_raw_words = 0
        self.total_raw_lines = 0

    def scan_files(self) -> Dict[str, List[Path]]:
        """Collect Godot files in the project directory."""
        files: Dict[str, List[Path]] = {
            "project": [],
            "gdscript": [],
            "scene": [],
            "resource": [],
        }

        proj_file = self.project_path / "project.godot"
        if proj_file.exists():
            files["project"].append(proj_file)

        for root, dirs, filenames in os.walk(self.project_path):
            # Ignore hidden or build dirs
            dirs[:] = [d for d in dirs if not d.startswith(".") and d not in IGNORED_DIRS]
            if Path(root).name == "addons" and "graphify_gdscript" in dirs:
                dirs.remove("graphify_gdscript")  # our own editor plugin is not game code
            if proj_file.exists() and root != str(self.project_path) and "project.godot" in filenames:
                # A nested, separate Godot project - not part of this one.
                dirs[:] = []
                continue
            for f in filenames:
                p = Path(root) / f
                ext = p.suffix.lower()
                if ext == ".gd":
                    files["gdscript"].append(p)
                elif ext == ".tscn":
                    files["scene"].append(p)
                elif ext == ".tres":
                    files["resource"].append(p)

        return files

    def build(self) -> nx.DiGraph:
        """Run extraction and build the full cross-referenced knowledge graph."""
        file_map = self.scan_files()

        # 1. Extract project.godot first for autoloads and main scene
        for pf in file_map["project"]:
            res = self._safe_extract(extract_project_godot, pf)
            self._merge_extraction(res)
            for auto_name, auto_path in res.get("autoloads", {}).items():
                self.autoloads[auto_name] = {
                    "path": auto_path,
                    "nid": make_id("autoload", auto_name),
                }

        # 2. Extract all GDScript files
        for gdf in file_map["gdscript"]:
            res = self._safe_extract(extract_gdscript, gdf)
            self._merge_extraction(res)
            
            # Map res:// path
            rel = gdf.relative_to(self.project_path).as_posix()
            res_path = f"res://{rel}"
            file_nid = make_id(str(gdf))
            self.files_by_res_path[res_path] = file_nid
            self.files_by_res_path[rel] = file_nid
            self.source_path_by_res_path[res_path] = gdf.as_posix()

            # Count raw content
            try:
                txt = gdf.read_text(encoding="utf-8", errors="replace")
                self.total_raw_lines += len(txt.splitlines())
                self.total_raw_words += len(txt.split())
            except Exception:
                pass

        # 3. Extract all Scene files (.tscn)
        for scnf in file_map["scene"]:
            res = self._safe_extract(extract_tscn, scnf)
            self._merge_extraction(res)

            rel = scnf.relative_to(self.project_path).as_posix()
            res_path = f"res://{rel}"
            scene_nid = make_id(str(scnf))
            self.scenes_by_res_path[res_path] = scene_nid
            self.scenes_by_res_path[rel] = scene_nid

            try:
                txt = scnf.read_text(encoding="utf-8", errors="replace")
                self.total_raw_lines += len(txt.splitlines())
                self.total_raw_words += len(txt.split())
            except Exception:
                pass

        # 4. Extract all Resource files (.tres)
        for tresf in file_map["resource"]:
            res = self._safe_extract(extract_tres, tresf)
            self._merge_extraction(res)

            try:
                txt = tresf.read_text(encoding="utf-8", errors="replace")
                self.total_raw_lines += len(txt.splitlines())
                self.total_raw_words += len(txt.split())
            except Exception:
                pass

        # 5. Populate registry indexes from extracted nodes
        for nid, node in self.nodes.items():
            kind = node.get("kind")
            label = node.get("label", "")
            if kind == "class":
                self.classes_by_name[label] = nid
                src = node.get("source_file", "")
                if src and "." not in label:
                    self.top_class_by_file.setdefault(src, label)
            elif kind == "signal":
                sig_name = node.get("signal_name") or label.split(".")[-1]
                self.signals_by_name.setdefault(sig_name, []).append(nid)
                owner_class = node.get("owner_class") or (label.rsplit(".", 1)[0] if "." in label else "")
                src = node.get("source_file", "")
                if owner_class:
                    self.signals_by_key.setdefault((src, owner_class, sig_name), []).append(nid)
                self.signals_by_file.setdefault((src, sig_name), []).append(nid)

        # 6. Cross-reference resolution
        self._resolve_cross_references()

        # 7. Construct NetworkX graph
        for nid, data in self.nodes.items():
            self.graph.add_node(nid, **data)

        for edge in self.edges:
            src = edge["source"]
            tgt = edge["target"]
            if src in self.nodes and tgt in self.nodes:
                self.graph.add_edge(src, tgt, **edge)

        return self.graph

    def _safe_extract(self, extractor, path: Path) -> dict:
        """Run one extractor; a single malformed file must not abort the whole build."""
        try:
            return extractor(path, root=self.project_path)
        except Exception as e:
            print(f"[graphify-gdscript] skipped {path}: {type(e).__name__}: {e}", file=sys.stderr)
            return {"nodes": [], "edges": []}

    def _merge_extraction(self, res: dict) -> None:
        """Merge a file's nodes and edges into builder collections."""
        for n in res.get("nodes", []):
            nid = n["id"]
            existing = self.nodes.get(nid)
            if existing is None:
                self.nodes[nid] = n
            elif _is_reference_kind(existing.get("kind", "")) and not _is_reference_kind(n.get("kind", "")):
                # A real definition replaces a placeholder reference, keeping extra metadata.
                self.nodes[nid] = {**existing, **n}
            elif _is_reference_kind(n.get("kind", "")) and not _is_reference_kind(existing.get("kind", "")):
                # A reference must never clobber a definition (e.g. autoload_ref vs autoload_singleton).
                for k, v in n.items():
                    existing.setdefault(k, v)
            else:
                existing.update(n)

        for e in res.get("edges", []):
            self.edges.append(e)

    def _resolve_cross_references(self) -> None:
        """Link loose references across scenes, scripts, autoloads, and signals."""
        new_edges = []

        for edge in self.edges:
            relation = edge["relation"]
            tgt = edge["target"]
            src = edge["source"]

            # If target is a res:// path node reference
            tgt_node = self.nodes.get(tgt)
            if tgt_node and tgt_node.get("res_path"):
                rp = tgt_node["res_path"]
                # Resolve to real script or scene node
                resolved_nid = self.files_by_res_path.get(rp) or self.scenes_by_res_path.get(rp)
                if resolved_nid and resolved_nid != tgt:
                    new_edges.append({
                        "source": src,
                        "target": resolved_nid,
                        "relation": relation,
                        "confidence": "RESOLVED",
                        "source_file": edge.get("source_file", ""),
                        "source_location": edge.get("source_location", ""),
                        "weight": edge.get("weight", 1.0),
                    })

            # Autoload references: link to autoload implementation script
            if relation == "uses_autoload":
                auto_name = tgt_node.get("label", "").replace("Autoload:", "") if tgt_node else ""
                if auto_name in self.autoloads:
                    auto_info = self.autoloads[auto_name]
                    impl_path = auto_info["path"]
                    resolved_nid = self.files_by_res_path.get(impl_path)
                    if resolved_nid:
                        new_edges.append({
                            "source": src,
                            "target": resolved_nid,
                            "relation": "calls_singleton",
                            "confidence": "RESOLVED",
                            "source_file": edge.get("source_file", ""),
                            "source_location": edge.get("source_location", ""),
                            "weight": 1.5,
                        })

            # Signal emissions: link Signal:name to the declaration the caller can
            # actually reach. Signals with the same name in unrelated classes must
            # not be wired to each other (that produced false trace/query edges).
            if relation == "emits" and tgt_node and tgt_node.get("kind") == "signal_ref":
                sig_name = tgt_node.get("label", "").replace("Signal:", "")
                for real_sig_nid in self._resolve_emitted_signals(edge, src, sig_name):
                    new_edges.append({
                        "source": src,
                        "target": real_sig_nid,
                        "relation": relation,
                        "confidence": "RESOLVED",
                        "source_file": edge.get("source_file", ""),
                        "source_location": edge.get("source_location", ""),
                        "weight": 1.2,
                    })

            # Extends resolution: if base class exists in project
            if relation == "extends":
                base_label = tgt_node.get("label") if tgt_node else None
                if base_label and base_label in self.classes_by_name:
                    real_base_nid = self.classes_by_name[base_label]
                    if real_base_nid != tgt:
                        new_edges.append({
                            "source": src,
                            "target": real_base_nid,
                            "relation": "extends_project_class",
                            "confidence": "RESOLVED",
                            "source_file": edge.get("source_file", ""),
                            "source_location": edge.get("source_location", ""),
                            "weight": 2.0,
                        })

        self.edges.extend(new_edges)

    def _node_owner_class(self, node: dict) -> str:
        """Class name owning a function/signal node (for self-receiver resolution)."""
        owner = node.get("owner_class")
        if owner:
            return str(owner)
        label = str(node.get("label", ""))
        if node.get("kind") in ("class", "inner_class"):
            return label
        return label.rsplit(".", 1)[0] if "." in label else ""

    def _autoload_source_file(self, name: str) -> str:
        info = self.autoloads.get(name)
        if not info:
            return ""
        return self.source_path_by_res_path.get(info.get("path", ""), "")

    def _lookup_signal(self, source_file: str, owner_class: str | None, sig_name: str) -> List[str]:
        """Signals named ``sig_name`` declared in ``source_file``.

        When ``owner_class`` is known, only that class's declaration matches. With no
        owner (an autoload receiver addressed by singleton name) a file-wide lookup is
        allowed only when unambiguous: one matching declaration, or declarations
        narrowed to the file's top-level class.
        """
        if not source_file:
            return []
        if owner_class:
            return list(self.signals_by_key.get((source_file, owner_class, sig_name), []))
        hits = list(self.signals_by_file.get((source_file, sig_name), []))
        if len(hits) <= 1:
            return hits
        top = self.top_class_by_file.get(source_file)
        if top:
            narrowed = [nid for nid in hits if self.nodes.get(nid, {}).get("owner_class") == top]
            if narrowed:
                return narrowed
        return []

    def _resolve_emitted_signals(self, edge: dict, src: str, sig_name: str) -> List[str]:
        """Resolve one emit call to declaration node(s) it can actually target."""
        src_node = self.nodes.get(src, {})
        receiver = str(edge.get("receiver") or "").strip()

        if not receiver or receiver == "self":
            source_file = src_node.get("source_file") or edge.get("source_file", "")
            return self._lookup_signal(source_file, self._node_owner_class(src_node), sig_name)

        if receiver in self.autoloads:
            return self._lookup_signal(self._autoload_source_file(receiver), None, sig_name)

        if receiver in self.classes_by_name:
            class_node = self.nodes.get(self.classes_by_name[receiver], {})
            return self._lookup_signal(
                class_node.get("source_file", ""),
                class_node.get("label") or receiver,
                sig_name,
            )

        # A member/expression receiver we cannot resolve: keep the generic
        # Signal:<name> edge only rather than guessing across the whole project.
        return []

    def to_dict(self) -> dict:
        """Export serialized graph structure."""
        return {
            "nodes": list(self.nodes.values()),
            "edges": self.edges,
            "stats": {
                "total_nodes": len(self.nodes),
                "total_edges": len(self.edges),
                "total_files": len(set(self.files_by_res_path.values()) | set(self.scenes_by_res_path.values())),
                "raw_words": self.total_raw_words,
                "raw_lines": self.total_raw_lines,
                "estimated_raw_tokens": int(self.total_raw_words * 1.35),
            }
        }
