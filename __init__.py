"""Packed Library Update: update packed libraries to the current version of their source
file, or relocate them to another .blend."""

import bpy
from bpy.props import PointerProperty

from . import Packed_Library_Update as core
from . import UI

classes = (
    core.PackRelocatePending,
    core.PackRelocateSettings,
    UI.PACK_OT_relocate,
    UI.PACK_OT_update_self,
    UI.PACK_OT_apply_matches,
    UI.PACK_OT_pick_match,
    UI.PACK_OT_clear_match,
    UI.PACK_OT_open_report,
    UI.PACK_PT_relocate,
)


def register():
    for c in classes:
        bpy.utils.register_class(c)
    bpy.types.WindowManager.pack_relocate = PointerProperty(type=core.PackRelocateSettings)


def unregister():
    del bpy.types.WindowManager.pack_relocate
    for c in reversed(classes):
        bpy.utils.unregister_class(c)
