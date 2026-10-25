"""Official Case envelope write boundary; retain the native file tools."""
from .file_tools import Files


class OfficialWorkspaceFiles(Files):
    def _save(self, path, p, old, new, partial=False):
        # Both full replacement and local edits reach this shared commit point.
        # path()/read_path() retain the native traversal, link and version guards.
        relative = p.relative_to(self.root)
        if len(relative.parts) < 2 or relative.parts[0] != 'input':
            raise ValueError('official_write_outside_input: edit package files under input/')
        return super()._save(path, p, old, new, partial=partial)
