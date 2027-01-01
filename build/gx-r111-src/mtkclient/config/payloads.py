# MTK Flash Client (c) B.Kerler 2018-2025. GNU GPL v3.
# Modified for MTKClient Pro 3.0, December 2026. Stock service builds only.
# See LICENSE and ops/stock_tree.py for the build-time selection of features.
import os

class PathConfig:

    def __init__(self):
        curscript = os.path.realpath(__file__)
        self.scriptpath = os.path.dirname(curscript)

    def get_loader_path(self):
        return os.path.abspath(os.path.join(self.scriptpath, '..', 'Loader'))

    def get_payloads_path(self):
        return os.path.abspath(os.path.join(self.scriptpath, '..', 'payloads'))

    def get_gui_path(self):
        return os.path.abspath(os.path.join(self.scriptpath, '..', 'gui'))

    def get_images_path(self, file=''):
        return os.path.abspath(os.path.join(self.scriptpath, '..', 'gui', 'images', file))
