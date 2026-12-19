bl_info = {
    "name": "Packed Library Update",
    "author": "Bradley Animation",
    "version": (0, 4, 4),
    "blender": (5, 0, 0),
    "location": "3D Viewport > Sidebar (N) > Pack Update",
    "description": "Update packed libraries to the current version of their source file, or relocate them to another .blend",
    "category": "Import-Export",
}

import os
import re
import difflib
from datetime import datetime
import bpy
from bpy.props import (BoolProperty, CollectionProperty, EnumProperty, IntProperty,
                       PointerProperty, StringProperty)

REPORT_TEXT = "PackRelocate_Report"
MAX_LOCS = 6
MAX_HISTORY = 5                      # how many runs the report text keeps (newest first)
RUN_MARK = "##### RUN "              # first line of every run inside the report text
APPEND_WARNING = "This is an irreversible replacement, use this with caution."

BASES = ("Float", "Int", "Vector", "Color", "Bool", "String", "Rotation", "Matrix",
         "Menu", "Geometry", "Object", "Collection", "Image", "Material", "Texture",
         "Shader", "Bundle", "Closure")


# --------------------------------------------------------------------------
# helpers
# --------------------------------------------------------------------------

def base_type(socket_type):
    """'NodeSocketFloatDistance' -> 'Float' (subtype changes are ignored)."""
    s = socket_type.replace("NodeSocket", "")
    for b in BASES:
        if s.startswith(b):
            return b
    return s


def val_copy(v):
    if isinstance(v, str):
        return v
    try:
        return tuple(v)
    except TypeError:
        return v


def idp_copy(v):
    if hasattr(v, "to_list"):
        return v.to_list()
    if hasattr(v, "to_dict"):
        return v.to_dict()
    return v


def all_ids():
    try:
        return list(bpy.data.user_map().keys())     # every ID datablock of the file
    except Exception:
        pass
    ids = []
    for attr in dir(bpy.data):
        try:
            coll = getattr(bpy.data, attr)
        except Exception:
            continue
        if isinstance(coll, bpy.types.bpy_prop_collection):
            try:
                ids.extend(coll)
            except Exception:
                pass
    return ids


def similarity(a, b):
    return difflib.SequenceMatcher(None, a.lower(), b.lower()).ratio()


def iface_sockets(tree):
    """{(in_out, identifier): (name, socket_type)}"""
    out = {}
    for it in tree.interface.items_tree:
        if it.item_type == 'SOCKET':
            out[(it.in_out, it.identifier)] = (it.name, it.socket_type)
    return out


def build_mapping(old_tree, new_tree, fallback):
    old_s = iface_sockets(old_tree)
    new_s = iface_sockets(new_tree)
    mapping, used = {}, set()
    for key in old_s:
        if key in new_s:
            mapping[key] = key
            used.add(key)
    if fallback:
        for key, (name, typ) in old_s.items():
            if key in mapping:
                continue
            for nkey, (nname, ntyp) in new_s.items():
                if nkey in used or nkey[0] != key[0]:
                    continue
                if nname == name and typ == ntyp:
                    mapping[key] = nkey
                    used.add(nkey)
                    break
    return mapping, old_s, new_s


def diff_interface(old_s, new_s, mapping):
    out = []
    for key, (name, typ) in old_s.items():
        nk = mapping.get(key)
        if nk is None:
            out.append(('REMOVED', key, name, base_type(typ), None))
        elif base_type(typ) != base_type(new_s[nk][1]):
            out.append(('TYPE', key, name, base_type(typ), base_type(new_s[nk][1])))
    return out


def find_socket(node, key):
    coll = node.inputs if key[0] == 'INPUT' else node.outputs
    for s in coll:
        if s.identifier == key[1]:
            return s
    return None


def iter_trees():
    seen = set()

    def emit(label, owner, tree):
        if tree is None:
            return
        p = tree.as_pointer()
        if p in seen:
            return
        seen.add(p)
        yield label, owner, tree

    for coll, kind in ((bpy.data.materials, "Material"),
                       (bpy.data.worlds, "World"),
                       (bpy.data.lights, "Light"),
                       (bpy.data.textures, "Texture"),
                       (bpy.data.linestyles, "LineStyle")):
        for idb in coll:
            yield from emit(f"{kind} '{idb.name}'", idb, getattr(idb, "node_tree", None))
    for sc in bpy.data.scenes:
        for attr in ("compositing_node_group", "node_tree"):
            yield from emit(f"Scene '{sc.name}' compositor", sc, getattr(sc, attr, None))
    for ng in bpy.data.node_groups:
        yield from emit(f"NodeGroup '{ng.name}'", ng, ng)


def redraw_all(context):
    for win in context.window_manager.windows:
        for area in win.screen.areas:
            area.tag_redraw()


def find_lib(ptr):
    for l in bpy.data.libraries:
        if l.as_pointer() == ptr:
            return l
    return None


def lib_key(lib):
    """Normalised absolute path of a library (to recognise the same file twice)."""
    try:
        return os.path.normcase(os.path.abspath(bpy.path.abspath(lib.filepath)))
    except Exception:
        return lib.filepath


def base_name(name):
    """'5.3preset.blend.001' -> '5.3preset.blend'"""
    return re.sub(r"\.\d{3}$", "", name)


def visible_libraries():
    """One entry per source file: [(primary library, display name, groups, used, versions)].
    x.blend, x.blend.001, ... are versions of the same file and are shown together."""
    fams = {}
    for lib in bpy.data.libraries:
        groups = [ng for ng in bpy.data.node_groups if ng.library == lib]
        used = sum(1 for ng in groups if ng.users - int(ng.use_fake_user) > 0)
        fams.setdefault(lib_key(lib), []).append((lib, len(groups), used))
    out = []
    for items in fams.values():
        primary = max(items, key=lambda t: t[1])[0]
        shown = os.path.basename(primary.filepath.rstrip("/\\")) or primary.name
        out.append((primary, shown, sum(t[1] for t in items), sum(t[2] for t in items), len(items)))
    return out


def lib_family(lib):
    """All library entries that point to the same file as `lib` (Blender keeps one entry
    per version of the same file: x.blend, x.blend.001, x.blend.002 ...)."""
    key = lib_key(lib)
    fam = [l for l in bpy.data.libraries if lib_key(l) == key]
    return fam or [lib]


def lib_has_groups(ptr):
    """Direct check: does any node group still come from this library?"""
    for ng in bpy.data.node_groups:
        l = ng.library
        if l is not None and l.as_pointer() == ptr:
            return True
    return False


def used_library_ptrs():
    used = set()
    for ng in bpy.data.node_groups:            # direct lookup, no generic scan
        if ng.library is not None:
            used.add(ng.library.as_pointer())
    for i in all_ids():
        l = getattr(i, "library", None)
        if l is not None:
            used.add(l.as_pointer())
    for l in bpy.data.libraries:
        if l.parent is not None:
            used.add(l.parent.as_pointer())
    return used


def restore_paths(moved):
    for ptr, fp in moved:
        l = find_lib(ptr)
        if l is not None:
            try:
                l.filepath = fp
            except Exception:
                pass


def read_group_names(path):
    """Names of node groups in a .blend, without importing anything."""
    with bpy.data.libraries.load(path) as (src, dst):
        return list(src.node_groups)


def write_report(text):
    """Add this run to the report text. Newest run on top, older runs below,
    only the last MAX_HISTORY runs are kept (instead of overwriting everything)."""
    txt = bpy.data.texts.get(REPORT_TEXT) or bpy.data.texts.new(REPORT_TEXT)
    old = txt.as_string()
    entries = []
    if old.strip():
        parts = re.split(r"(?m)^(?=" + re.escape(RUN_MARK) + ")", old)
        entries = [p.strip("\n") for p in parts if p.strip()]
        if entries and not entries[0].startswith(RUN_MARK):
            # report written by an older version of the addon (no marker)
            entries[0] = RUN_MARK + "(earlier run)\n" + entries[0]
    stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    entries.insert(0, f"{RUN_MARK}{stamp}\n{text}")
    entries = entries[:MAX_HISTORY]
    txt.clear()
    txt.write("\n\n".join(entries) + "\n")
    try:
        txt.cursor_set(0)            # show the newest run when the text is opened
    except Exception:
        pass


# --------------------------------------------------------------------------
# report
# --------------------------------------------------------------------------

class Report:
    def __init__(self):
        self.groups = {}      # group name -> {'diff': [...], 'loc': {key: [str]}}
        self.notfound = []
        self.kept = []        # (root description, [group names])
        self.kept_count = 0
        self.manual = []      # manual picks that were used
        self.misc = []
        self.remapped = {}
        self.swapped_nodes = 0
        self.swapped_mods = 0
        self.removed = 0
        self.localized = 0
        self.passes = 0

    def loc(self, gname, key, text):
        lst = self.groups[gname]['loc'].setdefault(key, [])
        if text not in lst:
            lst.append(text)

    def render(self, header):
        L = list(header)
        L.append(f"Groups matched {len(self.groups)} | nodes swapped {self.swapped_nodes} | "
                 f"modifiers swapped {self.swapped_mods} | old groups removed {self.removed} | "
                 f"kept {self.kept_count} | passes {self.passes}")
        L.append("-" * 70)

        # ---- needs attention first ----
        if not self.kept and not self.notfound:
            L.append("Nothing needs attention (no kept old groups, nothing unmatched).")
            L.append("-" * 70)

        if self.kept:
            L.append(f"[1] OLD GROUPS KEPT ({self.kept_count}) - still used by:")
            for root, names in self.kept[:10]:
                L.append(f"* {root}")
                shown = sorted(names)[:8]
                L.append(f"    keeps {len(names)}: " + ", ".join(shown) + (" ..." if len(names) > 8 else ""))
            if len(self.kept) > 10:
                L.append(f"  ... +{len(self.kept) - 10} more")
            L.append("-" * 70)

        if self.notfound:
            L.append(f"[2] NOT FOUND IN NEW FILE ({len(self.notfound)}): " + ", ".join(self.notfound))
            L.append("    Pick a match in the panel ('Needs attention') and press Relocate again.")
            L.append("-" * 70)

        if self.manual:
            L.append("Matched manually: " + "; ".join(self.manual))
            L.append("-" * 70)

        # ---- lower priority: potential problems ----
        bad = {g: d for g, d in self.groups.items() if d['diff']}
        if bad:
            def weight(item):
                return -sum(len(v) for v in item[1]['loc'].values())
            L.append(f"[3] POSSIBLE SOCKET ISSUES ({len(bad)} group(s)) - not verified, lower priority:")
            for g, d in sorted(bad.items(), key=weight):
                L.append(f"* {g}")
                for kind, key, name, t_old, t_new in d['diff']:
                    io = "in " if key[0] == 'INPUT' else "out"
                    locs = d['loc'].get(key, [])
                    if kind == 'REMOVED':
                        what = f"REMOVED {io} '{name}' ({t_old})"
                    else:
                        what = f"TYPE    {io} '{name}'  {t_old} -> {t_new}"
                    use = f"{len(locs)} place(s)" if locs else "nothing linked"
                    L.append(f"    {what}   [{use}]")
                    for s in locs[:MAX_LOCS]:
                        L.append(f"        {s}")
                    if len(locs) > MAX_LOCS:
                        L.append(f"        ... +{len(locs) - MAX_LOCS} more")
            L.append("-" * 70)

        if self.remapped:
            L.append("Sockets matched by name/type instead of identifier:")
            for g, names in sorted(self.remapped.items()):
                L.append(f"* {g}: {', '.join(sorted(names))}")
            L.append("-" * 70)

        for m in self.misc:
            L.append(m)
        L.append("=" * 70)
        return "\n".join(L)


# --------------------------------------------------------------------------
# swapping a single group node
# --------------------------------------------------------------------------

def retarget_node(label, tree, node, gname, new_tree, mapping, old_s, new_s,
                  issue_keys, apply, rep):
    where = f"{label} > {node.name}"

    links = []
    for l in tree.links:
        if l.to_node == node:
            links.append(dict(io='INPUT', ident=l.to_socket.identifier,
                              other_node=l.from_node.name, other_ident=l.from_socket.identifier))
        elif l.from_node == node:
            links.append(dict(io='OUTPUT', ident=l.from_socket.identifier,
                              other_node=l.to_node.name, other_ident=l.to_socket.identifier))
    defaults = {}
    for s in node.inputs:
        if not s.is_linked and hasattr(s, "default_value"):
            try:
                defaults[('INPUT', s.identifier)] = (s.name, val_copy(s.default_value))
            except Exception:
                pass

    for lk in links:
        key = (lk['io'], lk['ident'])
        if key in issue_keys:
            rep.loc(gname, key, where)
        nk = mapping.get(key)
        if nk and nk != key:
            rep.remapped.setdefault(gname, set()).add(old_s[key][0])

    if not apply:
        return

    node.node_tree = new_tree
    rep.swapped_nodes += 1

    for key, (sname, v) in defaults.items():
        nk = mapping.get(key)
        if nk is None:
            continue
        s = find_socket(node, nk)
        if s is None:
            continue
        try:
            s.default_value = v
        except Exception:
            if key in issue_keys:
                rep.loc(gname, key, where + " (value)")

    for lk in links:
        nk = mapping.get((lk['io'], lk['ident']))
        if nk is None:
            continue
        this = find_socket(node, nk)
        other_node = tree.nodes.get(lk['other_node'])
        if this is None or other_node is None:
            continue
        other = find_socket(other_node, ('OUTPUT' if lk['io'] == 'INPUT' else 'INPUT',
                                         lk['other_ident']))
        if other is None:
            continue
        exists = any((l.from_socket == other and l.to_socket == this) or
                     (l.from_socket == this and l.to_socket == other) for l in tree.links)
        if not exists:
            try:
                if lk['io'] == 'INPUT':
                    tree.links.new(other, this)
                else:
                    tree.links.new(this, other)
            except Exception:
                rep.loc(gname, (lk['io'], lk['ident']), where + " (relink failed)")


# --------------------------------------------------------------------------
# swapping a Geometry Nodes modifier
# --------------------------------------------------------------------------

def retarget_modifier(ob, mod, gname, new_tree, mapping, old_s, new_s, issue_keys, apply, rep):
    where = f"Object '{ob.name}' > {mod.name}"
    try:
        keys = list(mod.keys())
    except Exception:
        keys = []
        for (io, ident) in old_s:
            if io != 'INPUT':
                continue
            for sfx in ("", "_use_attribute", "_attribute_name"):
                try:
                    mod[ident + sfx]
                    keys.append(ident + sfx)
                except Exception:
                    pass

    todo = []
    for k in keys:
        base, sfx = k, ""
        for s in ("_use_attribute", "_attribute_name"):
            if k.endswith(s):
                base, sfx = k[:-len(s)], s
        key = ('INPUT', base)
        if key not in old_s:
            continue
        try:
            v = idp_copy(mod[k])
        except Exception:
            continue
        if key in issue_keys:
            rep.loc(gname, key, where + " (value)")
        nk = mapping.get(key)
        if nk is not None:
            todo.append((nk[1] + sfx, v))

    if not apply:
        return
    mod.node_group = new_tree
    rep.swapped_mods += 1
    for k, v in todo:
        try:
            mod[k] = v
        except Exception:
            pass
    ob.update_tag()


# --------------------------------------------------------------------------
# one full scan over the file
# --------------------------------------------------------------------------

def swap_pass(pairs, apply, rep):
    count = 0
    for label, owner, tree in list(iter_trees()):
        if getattr(owner, "library", None) or tree.library:
            continue
        for node in list(tree.nodes):
            nt = getattr(node, "node_tree", None)
            if nt is not None and nt in pairs:
                new, mapping, old_s, new_s, issue_keys, gname = pairs[nt]
                retarget_node(label, tree, node, gname, new, mapping, old_s, new_s,
                              issue_keys, apply, rep)
                count += 1

    for ob in bpy.data.objects:
        if ob.library:
            continue
        for mod in ob.modifiers:
            if mod.type == 'NODES' and mod.node_group is not None and mod.node_group in pairs:
                new, mapping, old_s, new_s, issue_keys, gname = pairs[mod.node_group]
                try:
                    retarget_modifier(ob, mod, gname, new, mapping, old_s, new_s,
                                      issue_keys, apply, rep)
                    count += 1
                except Exception as e:
                    rep.misc.append(f"[Object '{ob.name}' > {mod.name}] failed: {e}")
    return count


# --------------------------------------------------------------------------
# removal of old groups
# --------------------------------------------------------------------------

def unmatched_state(names):
    """For each name: 'ok' (linked group exists), 'missing' (placeholder) or 'gone'."""
    out = {}
    for n in names:
        gs = [g for g in bpy.data.node_groups if g.name == n and g.library is not None]
        if not gs:
            out[n] = "gone"
        elif any(getattr(g, "is_missing", False) for g in gs):
            out[n] = "missing"
        else:
            out[n] = "ok"
    return out


def remove_unused(old_list, rep, unmatched):
    """Remove old groups nothing needs anymore. Groups used only by other old groups
    are removed together. Groups kept alive are summarised by their root cause."""
    old_set = set(old_list)
    umap = bpy.data.user_map(subset=old_list)
    outside_map, inner = {}, {}
    for g in old_list:
        outside, inside = [], []
        for u in umap.get(g, ()):
            if u == g:
                continue
            (inside if u in old_set else outside).append(u)
        inner[g] = inside
        if outside:
            outside_map[g] = outside

    blocked = set(outside_map)
    changed = True
    while changed:
        changed = False
        for g in old_list:
            if g not in blocked and any(u in blocked for u in inner[g]):
                blocked.add(g)
                changed = True

    def roots(g, seen):
        out = list(outside_map.get(g, ()))
        for u in inner[g]:
            if u in blocked and u not in seen:
                out.extend(roots(u, seen | {u}))
        return out

    chains = {}
    for g in old_list:
        if g not in blocked:
            continue
        uniq = {}
        for r in roots(g, {g}):
            uniq[r.as_pointer()] = r
        for r in uniq.values():
            lib = getattr(r, "library", None)
            d = f"{type(r).__name__} '{r.name}'" + (f" ({lib.name})" if lib else "")
            if r in unmatched:
                d += "  [no match in new file]"
            chains.setdefault(d, []).append(g.name)
    rep.kept = sorted(chains.items(), key=lambda kv: -len(kv[1]))
    rep.kept_count = len(blocked)

    removable = [g for g in old_list if g not in blocked]
    rep.removed = len(removable)
    if removable:
        bpy.data.batch_remove(removable)


# --------------------------------------------------------------------------
# append mode: make everything from the new library local (last step)
# --------------------------------------------------------------------------

def make_new_local(new_lib_ptr, rep):
    for _ in range(4):
        lib = find_lib(new_lib_ptr)
        if lib is None:
            return
        todo = [i for i in all_ids() if getattr(i, "library", None) == lib]
        if not todo:
            break
        done = 0
        for i in todo:
            try:
                i.make_local()
                done += 1
            except Exception:
                pass
        rep.localized += done
        if done == 0:
            break
    lib = find_lib(new_lib_ptr)
    if lib is None:
        return
    left = [i for i in all_ids() if getattr(i, "library", None) == lib]
    if left:
        rep.misc.append(f"Append: {len(left)} datablock(s) could not be made local and stay linked.")
    else:
        try:
            bpy.data.libraries.remove(lib)
        except Exception:
            pass


# --------------------------------------------------------------------------
# settings
# --------------------------------------------------------------------------

class PackRelocatePending(bpy.types.PropertyGroup):
    old_name: StringProperty()
    new_name: StringProperty()
    suggested: BoolProperty(default=False)


class PackRelocateSettings(bpy.types.PropertyGroup):
    mode: EnumProperty(
        name="Replace with",
        items=[('PACK', "Pack", "Link the new groups and keep them packed in this file"),
               ('LINK', "Link", "Link the new groups; the file depends on the external .blend"),
               ('APPEND', "Append", "Link while working, make everything local at the very end "
                                    "(no library is kept, lowest priority). "
                                    "IRREVERSIBLE: use with caution")],
        default='PACK')
    dry_run: BoolProperty(name="Dry run (report only)", default=False,
                          description="Analyse and report, change nothing")
    fallback: BoolProperty(name="Fallback match by name/type", default=False,
                           description="If a socket identifier is gone, try matching by socket name and type")
    remove_old: BoolProperty(name="Remove old groups when replaced", default=True,
                             description="Delete old node groups (and the library entry if it ends up empty)")
    iterations: IntProperty(name="Max passes", default=8, min=1, max=50,
                            description="Repeat the scan until nothing is left to swap (nested groups)")
    last_library: StringProperty()
    last_target: StringProperty()
    pending: CollectionProperty(type=PackRelocatePending)


# --------------------------------------------------------------------------
# core
# --------------------------------------------------------------------------

def run_relocate(op, context, lib_name, target):
    cfg = context.window_manager.pack_relocate
    lib = bpy.data.libraries.get(lib_name)
    if lib is None:
        op.report({'ERROR'}, f"Library '{lib_name}' no longer exists")
        return {'CANCELLED'}
    target = bpy.path.abspath(target)
    if not os.path.isfile(target):
        op.report({'ERROR'}, f"File not found: {target}")
        return {'CANCELLED'}

    # every library entry that points to the same file counts as one library
    family = lib_family(lib)
    fam_ptrs = [l.as_pointer() for l in family]
    old_groups = {}                     # group name -> [old groups, one per version]
    for ng in bpy.data.node_groups:
        if ng.library is not None and ng.library.as_pointer() in fam_ptrs:
            old_groups.setdefault(ng.name, []).append(ng)
    if not old_groups:
        op.report({'WARNING'}, "This library has no node groups")
        return {'CANCELLED'}

    same_path = os.path.normcase(os.path.abspath(target)) == lib_key(lib)
    moved = []
    if same_path:
        # update-in-place: move all old entries out of the way so Blender doesn't reuse them
        try:
            for i, l in enumerate(family):
                fp = l.filepath
                l.filepath = f"{fp}.__old__"
                moved.append((l.as_pointer(), fp))
        except Exception as e:
            restore_paths(moved)
            op.report({'ERROR'}, f"Could not prepare in-place update: {e}")
            return {'CANCELLED'}

    if lib_name != cfg.last_library or target != cfg.last_target:
        cfg.pending.clear()
    cfg.last_library = lib_name
    cfg.last_target = target

    try:
        return _do_relocate(op, context, cfg, fam_ptrs, moved, lib_name, target,
                            old_groups, same_path)
    except Exception:
        restore_paths(moved)
        raise


def _do_relocate(op, context, cfg, fam_ptrs, moved, lib_name, target, old_groups, same_path):
    apply = not cfg.dry_run
    rep = Report()
    mode = cfg.mode

    def restore_path():
        restore_paths(moved)

    # ---- link the new groups (pack directly if the API supports it) ----
    pre_ptrs = {i.as_pointer() for i in all_ids()}
    rel = bool(bpy.data.filepath)
    try:
        if mode == 'PACK':
            cm = bpy.data.libraries.load(target, link=True, pack=True, relative=rel)
        else:
            cm = bpy.data.libraries.load(target, link=True, relative=rel)
    except TypeError:
        cm = bpy.data.libraries.load(target, link=True, relative=rel)

    manual = {it.old_name: it.new_name for it in cfg.pending if it.new_name}
    src_name = {n: manual.get(n, n) for n in old_groups}
    with cm as (src, dst):
        avail = list(src.node_groups)
        avail_set = set(avail)
        req = []
        for sn in src_name.values():
            if sn in avail_set and sn not in req:
                req.append(sn)
        dst.node_groups = list(req)             # Blender overwrites this list with the IDs
    by_new = {n: ng for n, ng in zip(req, list(dst.node_groups)) if ng is not None}
    loaded = {n: by_new[sn] for n, sn in src_name.items() if sn in by_new}
    rep.manual = [f"{o} -> {sn}" for o, sn in src_name.items() if o != sn and o in loaded]

    new_lib = next((ng.library for ng in loaded.values() if ng.library), None)
    if new_lib is not None and new_lib.as_pointer() in fam_ptrs:
        restore_path()
        op.report({'ERROR'}, "Blender reused the old library; cannot relocate to this file.")
        return {'CANCELLED'}
    new_lib_ptr = new_lib.as_pointer() if new_lib is not None else None
    new_lib_is_new = new_lib is not None and new_lib_ptr not in pre_ptrs

    unmatched_names = [n for n in old_groups if n not in loaded]
    rep.notfound = list(unmatched_names)

    # ---- track the unmatched groups through every step, to see if anything damages them ----
    trace = []

    def snap(stage):
        if apply and unmatched_names:
            trace.append((stage, unmatched_state(unmatched_names)))

    snap("linking the new library")

    # ---- pair old -> new ----
    pairs = {}
    for name, new in loaded.items():
        versions = old_groups[name]
        for old in versions:
            if old.bl_idname != new.bl_idname:
                msg = f"{name} (tree type differs)"
                if msg not in rep.notfound:
                    rep.notfound.append(msg)
                continue
            mapping, old_s, new_s = build_mapping(old, new, cfg.fallback)
            diff = diff_interface(old_s, new_s, mapping)
            label = name if len(versions) == 1 else f"{name} [{old.library.name}]"
            rep.groups[label] = {'diff': diff, 'loc': {}}
            issue_keys = {d[1] for d in diff}
            pairs[old] = (new, mapping, old_s, new_s, issue_keys, label)

    # ---- swap, repeated until nothing changes ----
    max_passes = cfg.iterations if apply else 1
    for p in range(max_passes):
        n = swap_pass(pairs, apply, rep)
        rep.passes = p + 1
        if n == 0:
            break

    snap("swapping nodes")

    # ---- cleanup / final steps ----
    if apply:
        if cfg.remove_old and pairs:
            unmatched = {g for gs in old_groups.values() for g in gs if g not in pairs}
            remove_unused(list(pairs.keys()), rep, unmatched)
            snap("removing old groups")
            # A packed library is two entries in Blender (an empty parent + the entry that owns
            # the groups). Removing the "empty" one deletes the other one too. So library entries
            # are only removed when no entry of the whole family holds anything anymore.
            used = used_library_ptrs()
            family_in_use = any(p in used or lib_has_groups(p) for p in fam_ptrs)
            if not family_in_use:
                for ptr in fam_ptrs:
                    l = find_lib(ptr)
                    if l is not None:
                        try:
                            bpy.data.libraries.remove(l)
                        except Exception:
                            pass

        snap("removing unused old libraries")

        if new_lib_ptr is not None:
            if mode == 'PACK':
                nl = find_lib(new_lib_ptr)
                if nl is not None and getattr(nl, "packed_file", None) is None:
                    try:
                        bpy.ops.file.pack_libraries()
                    except Exception as e:
                        rep.misc.append(f"Could not pack the new library automatically ({e}). "
                                        f"Use File > External Data > Pack Linked Libraries.")
            elif mode == 'APPEND':
                make_new_local(new_lib_ptr, rep)

        snap("packing / localizing the new library")

        # give the new library the plain file name when it is free (avoids x.blend.00N piling up)
        nl = find_lib(new_lib_ptr) if new_lib_ptr is not None else None
        if nl is not None:
            want = os.path.basename(target)
            if nl.name != want and bpy.data.libraries.get(want) is None:
                try:
                    nl.name = want
                except Exception:
                    pass

        # old libraries that survived (they still hold groups without a match in the new file)
        # get their original path back, so they are not left pointing to a dummy path
        snap("renaming the new library")
        left = [find_lib(p) for p in fam_ptrs if find_lib(p) is not None]
        restore_paths(moved)
        snap("restoring old library paths")
        if left:
            rep.misc.append(f"{len(left)} old library entry(ies) kept because they still hold "
                            f"groups that are in use or have no match in the new file.")
        if unmatched_names:
            keep = {n for n in unmatched_names}
            for ng in bpy.data.node_groups:
                if ng.library is not None and ng.name in keep:
                    cfg.last_library = ng.library.name    # a library that really still exists
                    break
    else:
        restore_path()
        if new_lib_is_new:
            nl = find_lib(new_lib_ptr)
            if nl is not None:
                try:
                    bpy.data.libraries.remove(nl)
                except Exception as e:
                    rep.misc.append(f"Could not remove temporary library after dry run: {e}")

    # ---- pending list for the panel (unmatched groups + suggestions) ----
    existing = {it.old_name: (it.new_name, it.suggested) for it in cfg.pending}
    used_new = {src_name[n] for n in loaded}
    candidates = [a for a in avail if a not in used_new]
    cfg.pending.clear()
    for n in unmatched_names:
        it = cfg.pending.add()
        it.old_name = n
        if n in existing and existing[n][0] in avail_set:
            it.new_name, it.suggested = existing[n]
        elif candidates:
            best = max(candidates, key=lambda c: similarity(n, c))
            if similarity(n, best) >= 0.6:
                it.new_name, it.suggested = best, True

    # ---- verify: the report must say what really happened to the unmatched groups ----
    lost_names = []
    if apply and unmatched_names and trace:
        final = trace[-1][1]
        lost = [n for n in unmatched_names if final[n] != "ok"]
        lost_names = lost
        if lost:
            for n in lost:
                stage = next((st for st, state in trace if state[n] != "ok"), trace[-1][0])
                rep.misc.append(f"!! LOST: unmatched group '{n}' is {final[n]} "
                                f"(first noticed after: {stage}).")
        else:
            rep.misc.append(f"Verified: all {len(unmatched_names)} unmatched group(s) are still "
                            f"present and linked.")

    # ---- output ----
    header = ["=" * 70,
              f"PACK UPDATE  |  {'APPLIED' if apply else 'DRY RUN'}  |  mode: {mode}"
              + ("  |  in-place update" if same_path else ""),
              f"old: {lib_name}",
              f"new: {target}"]
    if mode == 'APPEND' and apply:
        header.append("!! WARNING: " + APPEND_WARNING)
    header.append("=" * 70)
    text = rep.render(header)
    print("\n" + text + "\n")
    write_report(text)

    msg = (f"{'Dry run' if not apply else 'Done'}: {len(pairs)} group(s) matched, "
           f"{rep.swapped_nodes} node(s) swapped, {rep.removed} old group(s) removed, "
           f"{rep.kept_count} kept, {len(unmatched_names)} unmatched.")
    if lost_names:
        msg += f" !! {len(lost_names)} unmatched group(s) were LOST, see the report."
    if mode == 'APPEND' and apply:
        msg += " WARNING: " + APPEND_WARNING
    op.report({'WARNING'} if (rep.kept_count or unmatched_names or (mode == 'APPEND' and apply))
              else {'INFO'}, msg)
    redraw_all(context)
    return {'FINISHED'}


# --------------------------------------------------------------------------
# operators
# --------------------------------------------------------------------------

class PACK_OT_relocate(bpy.types.Operator):
    bl_idname = "pack.relocate"
    bl_label = "Relocate Packed Library"
    bl_description = "Remap node groups of this library to the matching ones in another .blend"
    bl_options = {'REGISTER', 'UNDO'}

    library_name: StringProperty(options={'HIDDEN'})
    filepath: StringProperty(subtype='FILE_PATH')
    filter_glob: StringProperty(default="*.blend", options={'HIDDEN'})

    def invoke(self, context, event):
        lib = bpy.data.libraries.get(self.library_name)
        if lib:
            try:
                p = bpy.path.abspath(lib.filepath)
                d = os.path.dirname(p)
                if os.path.isdir(d):
                    self.filepath = d + os.sep      # open in that folder, nothing preselected
            except Exception:
                pass
        context.window_manager.fileselect_add(self)
        return {'RUNNING_MODAL'}

    def draw(self, context):
        cfg = context.window_manager.pack_relocate
        if cfg.mode == 'APPEND' and not cfg.dry_run:
            col = self.layout.column(align=True)
            col.alert = True
            col.label(text="Append mode", icon='ERROR')
            col.label(text="This is an irreversible")
            col.label(text="replacement, use this")
            col.label(text="with caution.")

    def execute(self, context):
        return run_relocate(self, context, self.library_name, self.filepath)


def confirm_if_append(op, context, event):
    cfg = context.window_manager.pack_relocate
    if cfg.mode == 'APPEND' and not cfg.dry_run:
        try:
            return context.window_manager.invoke_confirm(
                op, event, title="Append mode", message=APPEND_WARNING,
                confirm_text="Replace anyway")
        except (AttributeError, TypeError):
            pass
    return op.execute(context)


class PACK_OT_update_self(bpy.types.Operator):
    bl_idname = "pack.update_self"
    bl_label = "Update from Source File"
    bl_description = ("Relocate the library to its own source file: every version of its node groups "
                      "(x.blend, x.blend.001, ...) is replaced by the current ones in that file")
    bl_options = {'REGISTER', 'UNDO'}

    library_name: StringProperty(options={'HIDDEN'})

    def invoke(self, context, event):
        return confirm_if_append(self, context, event)

    def execute(self, context):
        lib = bpy.data.libraries.get(self.library_name)
        if lib is None:
            self.report({'ERROR'}, f"Library '{self.library_name}' no longer exists")
            return {'CANCELLED'}
        return run_relocate(self, context, lib.name, lib.filepath)


class PACK_OT_apply_matches(bpy.types.Operator):
    bl_idname = "pack.apply_matches"
    bl_label = "Relocate Again"
    bl_description = "Run the relocation again against the same target file, using the picked matches"
    bl_options = {'REGISTER', 'UNDO'}

    def invoke(self, context, event):
        return confirm_if_append(self, context, event)

    def execute(self, context):
        cfg = context.window_manager.pack_relocate
        if not cfg.last_library or not cfg.last_target:
            self.report({'ERROR'}, "Nothing to repeat yet; run Relocate first")
            return {'CANCELLED'}
        lib_name = cfg.last_library
        if bpy.data.libraries.get(lib_name) is None:
            # the library used last time was cleaned up: use one that still holds a pending group
            pending = {it.old_name for it in cfg.pending}
            for ng in bpy.data.node_groups:
                if ng.library is not None and ng.name in pending:
                    lib_name = ng.library.name
                    break
            else:
                self.report({'ERROR'}, "The library used before no longer exists and no "
                                       "unmatched group is left to relocate")
                return {'CANCELLED'}
            cfg.last_library = lib_name       # keep the pending list
        return run_relocate(self, context, lib_name, cfg.last_target)


_PICK_ITEMS = [("", "(none)", "")]


def _pick_items(self, context):
    return _PICK_ITEMS


class PACK_OT_pick_match(bpy.types.Operator):
    bl_idname = "pack.pick_match"
    bl_label = "Pick Match"
    bl_description = "Search the target file for the node group that replaces this one"
    bl_property = "choice"

    index: IntProperty(options={'HIDDEN'})
    choice: EnumProperty(name="Group", items=_pick_items)

    def invoke(self, context, event):
        global _PICK_ITEMS
        cfg = context.window_manager.pack_relocate
        if not (0 <= self.index < len(cfg.pending)):
            return {'CANCELLED'}
        try:
            names = read_group_names(cfg.last_target)
        except Exception as e:
            self.report({'ERROR'}, f"Cannot read target file: {e}")
            return {'CANCELLED'}
        old = cfg.pending[self.index].old_name
        names.sort(key=lambda n: -similarity(old, n))
        _PICK_ITEMS = [(n, n, "") for n in names] or [("", "(no node groups)", "")]
        context.window_manager.invoke_search_popup(self)
        return {'RUNNING_MODAL'}

    def execute(self, context):
        cfg = context.window_manager.pack_relocate
        if 0 <= self.index < len(cfg.pending) and self.choice:
            it = cfg.pending[self.index]
            it.new_name = self.choice
            it.suggested = False
        redraw_all(context)
        return {'FINISHED'}


class PACK_OT_clear_match(bpy.types.Operator):
    bl_idname = "pack.clear_match"
    bl_label = "Clear Match"
    bl_description = "Don't match this group (it will be kept)"

    index: IntProperty(options={'HIDDEN'})

    def execute(self, context):
        cfg = context.window_manager.pack_relocate
        if 0 <= self.index < len(cfg.pending):
            it = cfg.pending[self.index]
            it.new_name = ""
            it.suggested = False
        redraw_all(context)
        return {'FINISHED'}


class PACK_OT_open_report(bpy.types.Operator):
    bl_idname = "pack.open_report"
    bl_label = "Open Report"
    bl_description = f"Show the report (newest run on top, last {MAX_HISTORY} runs kept) in a new Text Editor window"

    def execute(self, context):
        txt = bpy.data.texts.get(REPORT_TEXT)
        if txt is None:
            self.report({'INFO'}, "No report yet")
            return {'CANCELLED'}
        bpy.ops.wm.window_new()
        win = context.window_manager.windows[-1]
        area = win.screen.areas[0]
        area.type = 'TEXT_EDITOR'
        area.spaces.active.text = txt
        return {'FINISHED'}


# --------------------------------------------------------------------------
# panel
# --------------------------------------------------------------------------

class PACK_PT_relocate(bpy.types.Panel):
    bl_label = "Packed Library Update"
    bl_idname = "PACK_PT_relocate"
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = "Pack Update"

    def draw(self, context):
        layout = self.layout
        cfg = context.window_manager.pack_relocate

        layout.label(text="Replace with")
        layout.row().prop(cfg, "mode", expand=True)
        if cfg.mode == 'APPEND':
            wbox = layout.box()
            wbox.alert = True
            wbox.label(text="This is an irreversible replacement,", icon='ERROR')
            wbox.label(text="use this with caution.")
        col = layout.column(align=True)
        col.prop(cfg, "dry_run")
        col.prop(cfg, "remove_old")
        col.prop(cfg, "fallback")
        col.prop(cfg, "iterations")

        layout.separator()
        layout.label(text="Libraries")
        if not bpy.data.libraries:
            layout.label(text="No libraries in this file", icon='INFO')
        for lib, shown, n_groups, used, n_versions in visible_libraries():
            box = layout.box()
            packed = getattr(lib, "packed_file", None) is not None
            box.label(text=shown, icon='PACKAGE' if packed else 'LIBRARY_DATA_DIRECT')
            info = f"{n_groups} groups, {used} in use"
            shown_versions = n_versions - 1     # Blender lists one extra entry; hard-coded -1
            if shown_versions > 1:
                info += f", {shown_versions} versions"
            box.label(text=info)
            row = box.row(align=True)
            op = row.operator("pack.update_self", text="Update", icon='FILE_REFRESH')
            op.library_name = lib.name
            op = row.operator("pack.relocate", text="Relocate...", icon='FILEBROWSER')
            op.library_name = lib.name

        if len(cfg.pending):
            layout.separator()
            box = layout.box()
            box.label(text=f"Needs attention ({len(cfg.pending)} not matched)", icon='ERROR')
            if cfg.last_target:
                box.label(text="Target: " + os.path.basename(cfg.last_target), icon='FILE_BLEND')
            for i, it in enumerate(cfg.pending):
                split = box.split(factor=0.45, align=True)
                split.label(text=it.old_name)
                row = split.row(align=True)
                txt = it.new_name or "Pick..."
                if it.new_name and it.suggested:
                    txt += "  (suggested)"
                p = row.operator("pack.pick_match", text=txt, icon='VIEWZOOM')
                p.index = i
                if it.new_name:
                    c = row.operator("pack.clear_match", text="", icon='X')
                    c.index = i
            box.operator("pack.apply_matches", icon='FILE_REFRESH')

        layout.separator()
        layout.operator("pack.open_report", icon='TEXT')


# --------------------------------------------------------------------------

classes = (PackRelocatePending, PackRelocateSettings, PACK_OT_relocate, PACK_OT_update_self,
           PACK_OT_apply_matches,
           PACK_OT_pick_match, PACK_OT_clear_match, PACK_OT_open_report, PACK_PT_relocate)


def register():
    for c in classes:
        bpy.utils.register_class(c)
    bpy.types.WindowManager.pack_relocate = PointerProperty(type=PackRelocateSettings)


def unregister():
    del bpy.types.WindowManager.pack_relocate
    for c in reversed(classes):
        bpy.utils.unregister_class(c)


if __name__ == "__main__":
    register()
