"""Packed Library Update: operators and sidebar panel."""

import os
import bpy
from bpy.props import EnumProperty, IntProperty, StringProperty

from .Packed_Library_Update import (APPEND_WARNING, MAX_HISTORY, REPORT_TEXT, read_group_names, redraw_all,
                   run_relocate, similarity, visible_libraries)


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
