# Packed Library Update

This repository contains a Blender addon that addresses the Packed Library Update issue. Made with Claude assistance. Note this addon currently only works for node groups and modifier. There are also no plans to publish it on the Blender Extensions platform. See the reasons below for more details.

## Background

Packed Library is intended to be a hybrid between **Link** and **Append**.

The idea is to link to an external library to ensure users always have access to the latest assets, while also keeping a local copy to prevent broken files if the original library becomes unavailable.

This allows project files to be shared with colleagues or clients without worrying about broken library references.

With the introduction of the **Pack** function in Blender 5.0, the appending part of this functionality was generally completed. However, the linking functionality has never been implemented.

See: https://projects.blender.org/blender/blender/issues/147050

As a result, every time you update your assets, your working file ends up accumulating another sub-version of the library.

<img width="832" height="222" alt="image" src="https://github.com/user-attachments/assets/a6dc87b5-9750-4221-bdd7-431e8494104a" />

The intended linking functionality should:

1. Replace and update outdated libraries with the latest version.
2. Clean up all outdated sub-versions.

This addon aims to provide that missing functionality.

**Note:** This addon is intended as a temporary solution rather than a permanent replacement for native Blender functionality. It is not planned for submission to the Blender Extensions platform, as it would become obsolete once the functionality is properly implemented in Blender itself.

---

## Documentation

### 1. Main Panel

The addon is accessible through the N-panel under **Packed Update**.

<img width="279" height="553" alt="Panel" src="https://github.com/user-attachments/assets/ccbaaca8-ee83-45f8-9cd4-2f42fd2a66a7" />

You can choose how to replace your library using one of three methods:

- **Pack:** The default option, following Blender's intended Packed Library workflow. However, as mentioned above, it currently has limitations when updating existing libraries.
- **Link:** Replaces the library using Blender's native linking functionality.
- **Append:** Replaces the library by appending its contents into the current project.

**Important:** Append is irreversible in terms of library references. It fully localizes the library contents, removing their connection to the original library and losing the original library address.

### 2. Library Management

The next section displays the Blender libraries currently referenced by your project. In this example, we have `essential.blend` and `preset.blend`.

Each library has two main operations:

**Update**

Primarily intended for the Pack workflow.

As mentioned earlier, it performs two tasks:

1. Replaces and updates outdated sub-libraries with the latest version.
2. Cleans up all outdated sub-versions.

**Relocate**

Used when the original asset library has moved to a different location.

This is similar to Blender's native **Relocate** functionality for linked assets, which is not currently available for Packed Libraries.

### 3. Relocation

After relocating a library, the addon will display a summary of the operation as a warning report.

<img width="573" height="54" alt="image" src="https://github.com/user-attachments/assets/89be9b2e-a80f-4424-a7c5-793774f8fbd8" />

By default, replaced libraries are removed from the project to reduce file size. This behavior is controlled by the **Remove old groups when replaced** setting.

#### Understanding the relocation report

For example, you might encounter a warning like:

`8 kept, 1 unmatched`

The updated library list may look something like this:

<img width="284" height="494" alt="Library list" src="https://github.com/user-attachments/assets/f0ca0f10-93a9-4b2c-8124-1c3670a1f60e" />

Most node groups have been successfully relocated and updated, while some remain unchanged.

There are two things worth noting:

- **Kept:** A node group was not replaced and remains in the project.
- **Unmatched:** A node group could not be found in the relocation target.

In this example, 1 unmatched node group was caused by a name change of the asset in the original library.

8 additional nodes are kept because they are used by this unmatched nodes.

If the node group exists under a different name in the relocated library, you can search for its new name and hit Relocate Again.

Otherwise, you could manually assign relocate library to another different relocation target.

<img width="321" height="129" alt="Manual relocation" src="https://github.com/user-attachments/assets/46a7d4e8-4d5a-43f0-aee1-70dc47531cf2" />

For other node groups that were not replaced, you can find more information through **Open Report**.

#### Open Report

The report is written to Blender's Text Editor under the name `PackRelocate_Report`.

<img width="724" height="350" alt="Relocation report" src="https://github.com/user-attachments/assets/75febcd9-baf6-4f7a-b8ad-29ef692569f7" />

The report mainly explains why certain node groups could not be replaced.

It also provides additional information about changes in the updated node groups, such as removed sockets and other structural differences.

Since the system cannot determine how each node group is used or how its updates might affect existing setups, these potential breakages must ultimately be handled by the users.

As an addon, the best it can do is generate this relocation report to inform users of potential changes and their possible consequences.
