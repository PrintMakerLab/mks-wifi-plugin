# Copyright (c) 2021
# MKS Plugin is released under the terms of the AGPLv3 or higher.

from UM.i18n import i18nCatalog
from UM.Logger import Logger
from UM.Settings.DefinitionContainer import DefinitionContainer
from UM.Application import Application

from UM.Settings.ContainerRegistry import ContainerRegistry
from cura.MachineAction import MachineAction
from cura.CuraApplication import CuraApplication

from PyQt6.QtCore import pyqtSignal, pyqtProperty, pyqtSlot, QObject

import os.path
import json

from . import Constants
from . import utils

catalog = i18nCatalog("mksplugin")

class MachineConfig(MachineAction):
    def __init__(self, parent=None):
        super().__init__("MachineConfig", catalog.i18nc("@action", "MKS WiFi Plugin"))
        self._qml_url = os.path.join("qml", "MachineConfig.qml")
        ContainerRegistry.getInstance().containerAdded.connect(self._onContainerAdded)

        self._application = CuraApplication.getInstance()
        self._network_plugin = None
        self.__additional_components_view = None

        # Try to get version information from plugin.json
        plugin_file_path = os.path.join(os.path.dirname(
            os.path.abspath(__file__)), "plugin.json")
        try:
            with open(plugin_file_path, encoding="utf-8") as plugin_file:
                plugin_info = json.load(plugin_file)
                self._plugin_version = plugin_info["version"]
        except Exception as e:
            # The actual version info is not critical to have so we can continue
            self._plugin_version = "0.0"
            Logger.logException(
                "w", "Could not get version information for the plugin: " + str(e))

        # Try to get screenshot settings from screenshot.json
        screenshot_file_path = os.path.join(os.path.dirname(
            os.path.abspath(__file__)), "config", "screenshot.json")
        try:
            with open(screenshot_file_path, encoding="utf-8") as screenshot_file:
                self.screenshot_info = json.load(screenshot_file)
        except Exception as e:
            self.screenshot_info = []
            Logger.logException(
                "w", "Could not get information for the screenshot options: " + str(e))

        self._user_agent = ("%s/%s %s/%s" % (
            self._application.getApplicationName(),
            self._application.getVersion(),
            "MKSWifiPlugin",
            self._plugin_version
        )).encode()

        self._application.engineCreatedSignal.connect(
            self._createAdditionalComponentsView)

    printersChanged = pyqtSignal()
    printersTryToConnect = pyqtSignal()

    #camera view (experimental), begining#
    @pyqtSlot(result=bool)
    def isCameraViewEnabled(self):
        global_container_stack = Application.getInstance().getGlobalContainerStack()
        if global_container_stack:
            meta_data = global_container_stack.getMetaData()
            if Constants.IS_CAMERA_VIEW in meta_data:
                return True
        return False
    
    @pyqtSlot(str)
    def setCameraViewEnable(self, is_camera_view_enabled):
        global_container_stack = Application.getInstance().getGlobalContainerStack()
        if global_container_stack:
            if is_camera_view_enabled == "true":
                global_container_stack.setMetaDataEntry(Constants.IS_CAMERA_VIEW, is_camera_view_enabled)
            else:
                global_container_stack.setMetaDataEntry(Constants.IS_CAMERA_VIEW, None)
                global_container_stack.removeMetaDataEntry(Constants.IS_CAMERA_VIEW)

    @pyqtSlot(result=str)
    def getCameraUrl(self):
        global_container_stack = Application.getInstance().getGlobalContainerStack()
        if global_container_stack:
            meta_data = global_container_stack.getMetaData()
            if Constants.CAMERA_URL in meta_data:
                return global_container_stack.getMetaDataEntry(Constants.CAMERA_URL)
        return "" 
    
    @pyqtSlot(str)
    def setCameraUrl(self, camera_url):
        global_container_stack = Application.getInstance().getGlobalContainerStack()
        if global_container_stack:
            if camera_url != "":
                global_container_stack.setMetaDataEntry(Constants.CAMERA_URL, camera_url)
            else:
                global_container_stack.setMetaDataEntry(Constants.CAMERA_URL, None)
                global_container_stack.removeMetaDataEntry(Constants.CAMERA_URL)

    @pyqtSlot(result=str)
    def getCameraVideoZoom(self):
        global_container_stack = Application.getInstance().getGlobalContainerStack()
        if global_container_stack:
            meta_data = global_container_stack.getMetaData()
            if Constants.CAMERA_VIDEO_ZOOM in meta_data:
                return global_container_stack.getMetaDataEntry(Constants.CAMERA_VIDEO_ZOOM)
        return "1.0"
    
    @pyqtSlot(str)
    def setCameraVideoZoom(self, camera_video_zoom):
        global_container_stack = Application.getInstance().getGlobalContainerStack()
        if global_container_stack:
            if camera_video_zoom != "1.0":
                global_container_stack.setMetaDataEntry(Constants.CAMERA_VIDEO_ZOOM, camera_video_zoom)
            else:
                global_container_stack.setMetaDataEntry(Constants.CAMERA_VIDEO_ZOOM, None)
                global_container_stack.removeMetaDataEntry(Constants.CAMERA_VIDEO_ZOOM)
    #camera view (experimental), end#

    @pyqtProperty(str, constant=True)
    def pluginVersion(self) -> str:
        return self._plugin_version

    @pyqtSlot()
    def startDiscovery(self):
        if not self._network_plugin:
            Logger.log("d", "Starting printer discovery.")
            self._network_plugin = self._application.getOutputDeviceManager(
            ).getOutputDevicePlugin(self._plugin_id)
            if not self._network_plugin:
                return
            self._network_plugin.printerListChanged.connect(
                self._onPrinterDiscoveryChanged)
            self.printersChanged.emit()

    # Re-filters the list of printers.
    @pyqtSlot()
    def reset(self):
        Logger.log("d", "Reset the list of found printers.")
        self.printersChanged.emit()

    @pyqtSlot(str)
    def removePrinter(self, address):
        if not self._network_plugin:
            return
        self._network_plugin.mks_remove_printer_from_list(address)

    @pyqtSlot(str, str)
    def setPrinter(self, prev_address, address):
        if self._network_plugin is not None:
            if prev_address == "" and address != "":
                self._network_plugin.mks_add_printer_to_list(address)

            if prev_address != "" and address != "":
                self._network_plugin.mks_edit_printer_in_list(prev_address, address)
        else:
            Logger.log("w", "Network plugin not found")
            
    def _onPrinterDiscoveryChanged(self, *args):
        self.printersChanged.emit()

    @pyqtProperty("QVariantList", notify=printersChanged)
    def foundDevices(self):
        if self._network_plugin:
            printers = self._network_plugin.getPrinters()
            printers.sort()
            return printers
        else:
            return []

    @pyqtSlot(str)
    def mks_disconnect_printer(self, address):
        Logger.log("d", "mks_disconnect_printer %s" % address)
        global_container_stack = self._application.getGlobalContainerStack()
        if global_container_stack:
            meta_data = global_container_stack.getMetaData()
            if Constants.CURRENT_IP in meta_data:
                global_container_stack.setMetaDataEntry(
                    Constants.CURRENT_IP, None)
                global_container_stack.removeMetaDataEntry(
                    Constants.CURRENT_IP)
        if self._network_plugin:
            self._network_plugin.mks_current_ip_check()

    @pyqtSlot(str)
    def mks_connect_printer(self, address):
        Logger.log("d", "mks_connect_printer %s", address)
        is_same_address = address == self.getCurrentAddress()
        global_container_stack = self._application.getGlobalContainerStack()
        if global_container_stack:
            global_container_stack.setMetaDataEntry(Constants.CURRENT_IP, address)

        if self._network_plugin:
            # Ensure that the connection states are refreshed.
            if is_same_address:
                # Connecting again after a lost connection must not cancel an upload
                self._network_plugin.mks_reconnect_current_printer()
            else:
                self._network_plugin.mks_current_ip_check()

    @pyqtSlot(result=bool)
    def pluginEnabled(self):
        global_container_stack = Application.getInstance().getGlobalContainerStack()
        if global_container_stack:
            meta_data = global_container_stack.getMetaData()
            if Constants.MKS_SUPPORT in meta_data:
                return True
        return False

    @pyqtSlot()
    def pluginEnable(self):
        Logger.log("d", "Try to turn MKS WiFi Plugin ON")
        global_container_stack = Application.getInstance().getGlobalContainerStack()
        if global_container_stack:
            meta_data = global_container_stack.getMetaData()
            if Constants.MKS_SUPPORT in meta_data:
                Logger.log("d", "Already ON")
                return
            global_container_stack.setMetaDataEntry(Constants.MKS_SUPPORT, "true")

    @pyqtSlot()
    def pluginDisable(self):
        Logger.log("d", "Try to turn MKS WiFi Plugin OFF")
        global_container_stack = Application.getInstance().getGlobalContainerStack()
        if global_container_stack:
            global_container_stack.setMetaDataEntry(Constants.MKS_SUPPORT, None)
            global_container_stack.removeMetaDataEntry(Constants.MKS_SUPPORT)
            global_container_stack.setMetaDataEntry(Constants.MAX_FILENAME_LEN, None)
            global_container_stack.removeMetaDataEntry(Constants.MAX_FILENAME_LEN)
            global_container_stack.setMetaDataEntry(Constants.UPDATE_INTERVAL, None)
            global_container_stack.removeMetaDataEntry(Constants.UPDATE_INTERVAL)
            global_container_stack.setMetaDataEntry(Constants.DEBUG_LOG, None)
            global_container_stack.removeMetaDataEntry(Constants.DEBUG_LOG)
            global_container_stack.setMetaDataEntry(Constants.SCREENSHOT_INDEX, None)
            global_container_stack.removeMetaDataEntry(Constants.SCREENSHOT_INDEX)
            global_container_stack.setMetaDataEntry(Constants.SIMAGE, None)
            global_container_stack.removeMetaDataEntry(Constants.SIMAGE)
            global_container_stack.setMetaDataEntry(Constants.GIMAGE, None)
            global_container_stack.removeMetaDataEntry(Constants.GIMAGE)
            global_container_stack.setMetaDataEntry(Constants.IS_PREVIEW_ENCODED, None)
            global_container_stack.removeMetaDataEntry(Constants.IS_PREVIEW_ENCODED)
            global_container_stack.setMetaDataEntry(Constants.CURRENT_IP, None)
            global_container_stack.removeMetaDataEntry(Constants.CURRENT_IP)
            global_container_stack.setMetaDataEntry(Constants.IP_LIST, None)
            global_container_stack.removeMetaDataEntry(Constants.IP_LIST)

    @pyqtSlot(result=bool)
    def WiFiSupportEnabled(self):
        global_container_stack = Application.getInstance().getGlobalContainerStack()
        if global_container_stack:
            meta_data = global_container_stack.getMetaData()
            if Constants.IP_LIST in meta_data:
                return True
        return False
    
    @pyqtSlot(result=str)
    def getMaxFilenameLen(self):
        global_container_stack = Application.getInstance().getGlobalContainerStack()
        if global_container_stack:
            meta_data = global_container_stack.getMetaData()
            if Constants.MAX_FILENAME_LEN in meta_data:
                return global_container_stack.getMetaDataEntry(Constants.MAX_FILENAME_LEN)
        return ""

    @pyqtSlot(str)
    def setMaxFilenameLen(self, filename_len):
        global_container_stack = Application.getInstance().getGlobalContainerStack()
        if global_container_stack:
            if filename_len != "":
                global_container_stack.setMetaDataEntry(Constants.MAX_FILENAME_LEN, filename_len)
            else:
                global_container_stack.setMetaDataEntry(Constants.MAX_FILENAME_LEN, None)
                global_container_stack.removeMetaDataEntry(Constants.MAX_FILENAME_LEN)

    @pyqtSlot(result=str)
    def getUpdateInterval(self) -> str:
        global_container_stack = Application.getInstance().getGlobalContainerStack()
        if global_container_stack:
            stored = global_container_stack.getMetaDataEntry(Constants.UPDATE_INTERVAL)
            return str(utils.parse_update_interval(stored))
        return str(utils.DEFAULT_UPDATE_INTERVAL)

    @pyqtSlot(str)
    def setUpdateInterval(self, update_interval: str) -> None:
        global_container_stack = Application.getInstance().getGlobalContainerStack()
        if not global_container_stack:
            return
        # The parser falls back to the default, so a changed value means it was invalid
        if str(utils.parse_update_interval(update_interval)) != update_interval:
            return
        # Reconnecting interrupts the monitor, so only do it for a real change
        if update_interval == self.getUpdateInterval():
            return

        if update_interval != str(utils.DEFAULT_UPDATE_INTERVAL):
            global_container_stack.setMetaDataEntry(Constants.UPDATE_INTERVAL, update_interval)
        else:
            global_container_stack.setMetaDataEntry(Constants.UPDATE_INTERVAL, None)
            global_container_stack.removeMetaDataEntry(Constants.UPDATE_INTERVAL)

        meta_data = global_container_stack.getMetaData()
        if self._network_plugin and Constants.CURRENT_IP in meta_data:
            self._network_plugin.mks_reconnect_current_printer()

    @pyqtSlot(result=bool)
    def isAutoFileRenamingEnabled(self):
        global_container_stack = Application.getInstance().getGlobalContainerStack()
        if global_container_stack:
            meta_data = global_container_stack.getMetaData()
            if Constants.AUTO_FILE_RENAMING in meta_data:
                return True
        return False

    @pyqtSlot(str)
    def setAutoFileRenaming(self, is_auto_file_renaming_enabled):
        global_container_stack = Application.getInstance().getGlobalContainerStack()
        if global_container_stack:
            if is_auto_file_renaming_enabled == "true":
                global_container_stack.setMetaDataEntry(Constants.AUTO_FILE_RENAMING, is_auto_file_renaming_enabled)
            else:
                global_container_stack.setMetaDataEntry(Constants.AUTO_FILE_RENAMING, None)
                global_container_stack.removeMetaDataEntry(Constants.AUTO_FILE_RENAMING)

    @pyqtSlot(result=bool)
    def isPrintAutostartEnabled(self):
        global_container_stack = Application.getInstance().getGlobalContainerStack()
        if global_container_stack:
            meta_data = global_container_stack.getMetaData()
            if Constants.AUTO_PRINT in meta_data:
                return True
        return False

    @pyqtSlot(str)
    def setPrintAutostart(self, is_auto_print_enabled):
        global_container_stack = Application.getInstance().getGlobalContainerStack()
        if global_container_stack:
            if is_auto_print_enabled == "true":
                global_container_stack.setMetaDataEntry(Constants.AUTO_PRINT, is_auto_print_enabled)
            else:
                global_container_stack.setMetaDataEntry(Constants.AUTO_PRINT, None)
                global_container_stack.removeMetaDataEntry(Constants.AUTO_PRINT)

    @pyqtSlot(result=bool)
    def isMonitorTabAutoOpenEnabled(self):
        global_container_stack = Application.getInstance().getGlobalContainerStack()
        if global_container_stack:
            meta_data = global_container_stack.getMetaData()
            if Constants.AUTO_MONITOR_TAB in meta_data:
                return True
        return False

    @pyqtSlot(str)
    def setMonitorTabAutoOpen(self, is_auto_open_enabled):
        global_container_stack = Application.getInstance().getGlobalContainerStack()
        if global_container_stack:
            if is_auto_open_enabled == "true":
                global_container_stack.setMetaDataEntry(Constants.AUTO_MONITOR_TAB, is_auto_open_enabled)
            else:
                global_container_stack.setMetaDataEntry(Constants.AUTO_MONITOR_TAB, None)
                global_container_stack.removeMetaDataEntry(Constants.AUTO_MONITOR_TAB)

    @pyqtSlot(result=bool)
    def isDebugLogEnabled(self) -> bool:
        global_container_stack = Application.getInstance().getGlobalContainerStack()
        if global_container_stack:
            return Constants.DEBUG_LOG in global_container_stack.getMetaData()
        return False

    @pyqtSlot(str)
    def setDebugLog(self, is_debug_log_enabled: str) -> None:
        # Only the presence of the key counts, so "off" has to remove it
        global_container_stack = Application.getInstance().getGlobalContainerStack()
        if global_container_stack:
            if is_debug_log_enabled == "true":
                global_container_stack.setMetaDataEntry(Constants.DEBUG_LOG, is_debug_log_enabled)
            else:
                global_container_stack.setMetaDataEntry(Constants.DEBUG_LOG, None)
                global_container_stack.removeMetaDataEntry(Constants.DEBUG_LOG)

    @pyqtSlot(result=bool)
    def supportScreenshot(self):
        global_container_stack = Application.getInstance().getGlobalContainerStack()
        if global_container_stack:
            meta_data = global_container_stack.getMetaData()
            if Constants.SCREENSHOT_INDEX in meta_data or Constants.SIMAGE in meta_data or Constants.GIMAGE in meta_data:
                return True
        return False

    @pyqtSlot(result=bool)
    def isPreviewEncoded(self):
        global_container_stack = Application.getInstance().getGlobalContainerStack()
        if global_container_stack:
            meta_data = global_container_stack.getMetaData()
            if Constants.IS_PREVIEW_ENCODED in meta_data:
                return True
        return False
    
    @pyqtSlot(str)
    def setPreviewEncodeSettings(self, is_preview_encoded):
        global_container_stack = Application.getInstance().getGlobalContainerStack()
        if global_container_stack:    
            Logger.log("d", "Is preview encoded: "+ str(is_preview_encoded))
            if is_preview_encoded == "true":
                global_container_stack.setMetaDataEntry(Constants.IS_PREVIEW_ENCODED, is_preview_encoded)   
            else:
                global_container_stack.setMetaDataEntry(Constants.IS_PREVIEW_ENCODED, None)
                global_container_stack.removeMetaDataEntry(Constants.IS_PREVIEW_ENCODED)

    @pyqtSlot(result="QVariantList")
    def getScreenshotOptions(self):
        Logger.log("d", "Trying to get screenshot options")
        options = sorted(self.screenshot_info, key=lambda k: k['index'])
        result = []
        result.append({"key": catalog.i18nc("@label", "Custom"), "value": 0})
        for option in options:
            result.append({"key": option["label"], "value": option["index"]}) 
        Logger.log("d", "Get screenshot options done")
        return result

    @pyqtSlot(str, result="QVariant")
    def getScreenshotSettings(self, label):
        Logger.log("d", "Get screenshot settings for: "+ label)
        result = {"simage": "", "gimage": '', "encoded": False}
        options = sorted(self.screenshot_info, key=lambda k: k['index'])
        for option in options:
            value = option["label"]
            if value == label:
                result["simage"] = option["simage"]
                result["gimage"] = option["gimage"]
                result["encoded"] = option["encoded"]
        return result

    @pyqtSlot(str)
    def setScreenshotIndex(self, index):
        Logger.log("d", "Trying to set screenshot index")
        global_container_stack = Application.getInstance().getGlobalContainerStack()
        if global_container_stack:
            if index != "":
                global_container_stack.setMetaDataEntry(Constants.SCREENSHOT_INDEX, index)        
                Logger.log("d", "Screenshot index - updated to "+ str(index))
            else:
                global_container_stack.setMetaDataEntry(Constants.SCREENSHOT_INDEX, None)
                global_container_stack.removeMetaDataEntry(Constants.SCREENSHOT_INDEX)          
                Logger.log("d", "Screenshot index - removed")      
        Logger.log("d", "Set screenshot index - completed")

    @pyqtSlot(result=str)
    def getScreenshotIndex(self):
        Logger.log("d", "Trying to get screenshot index")
        global_container_stack = Application.getInstance().getGlobalContainerStack()
        if global_container_stack:
            meta_data = global_container_stack.getMetaData()
            if Constants.SCREENSHOT_INDEX in meta_data:
                index = global_container_stack.getMetaDataEntry(Constants.SCREENSHOT_INDEX)
                Logger.log("d", "Current screenshot index is "+ str(index))
                return index
        Logger.log("d", "Can't get screenshot settings, use default index value")
        return "0"

    @pyqtSlot(result=str)
    def getSimage(self):
        global_container_stack = Application.getInstance().getGlobalContainerStack()
        if global_container_stack:
            meta_data = global_container_stack.getMetaData()
            if Constants.SIMAGE in meta_data:
                return global_container_stack.getMetaDataEntry(Constants.SIMAGE)
        return ""

    @pyqtSlot(result=str)
    def getGimage(self):
        global_container_stack = Application.getInstance().getGlobalContainerStack()
        if global_container_stack:
            meta_data = global_container_stack.getMetaData()
            if Constants.GIMAGE in meta_data:
                return global_container_stack.getMetaDataEntry(Constants.GIMAGE)
        return ""

    @pyqtSlot(str)
    def setSimage(self, simage):
        global_container_stack = Application.getInstance().getGlobalContainerStack()
        if global_container_stack:
            if simage != "":
                global_container_stack.setMetaDataEntry(Constants.SIMAGE, simage)
            else:
                global_container_stack.setMetaDataEntry(Constants.SIMAGE, None)
                global_container_stack.removeMetaDataEntry(Constants.SIMAGE)

    @pyqtSlot(str)
    def setGimage(self, gimage):
        global_container_stack = Application.getInstance().getGlobalContainerStack()
        if global_container_stack:
            if gimage != "":
                global_container_stack.setMetaDataEntry(Constants.GIMAGE, gimage)
            else:
                global_container_stack.setMetaDataEntry(Constants.GIMAGE, None)
                global_container_stack.removeMetaDataEntry(Constants.GIMAGE)

    @pyqtSlot()
    def printtest(self):
        Logger.log("d", "mks ready for click")

    @pyqtSlot(result=str)
    def getCurrentAddress(self):
        global_container_stack = self._application.getGlobalContainerStack()
        if global_container_stack:
            meta_data = global_container_stack.getMetaData()
            if Constants.CURRENT_IP in meta_data:
                return global_container_stack.getMetaDataEntry(Constants.CURRENT_IP)
        return ""

    @pyqtSlot()
    def loadConfigurationFromPrinter(self):
        machine_manager = self._application.getMachineManager()
        hotend_ids = machine_manager.printerOutputDevices[0].hotendIds
        for index in range(len(hotend_ids)):
            machine_manager.printerOutputDevices[0].hotendIdChanged.emit(
                index, hotend_ids[index])
        material_ids = machine_manager.printerOutputDevices[0].materialIds
        for index in range(len(material_ids)):
            machine_manager.printerOutputDevices[0].materialIdChanged.emit(
                index, material_ids[index])

    def _createAdditionalComponentsView(self):
        Logger.log("d", "Creating additional ui components for tft35.")

        # Create networking dialog
        path = os.path.join(os.path.dirname(
            os.path.abspath(__file__)), "qml",  "MKSConnectBtn.qml")
        self.__additional_components_view = CuraApplication.getInstance(
        ).createQmlComponent(path, {"manager": self})
        if not self.__additional_components_view:
            Logger.log("w", "Could not create ui components for tft35.")
            return

        # Create extra components
        self._application.addAdditionalComponent(
            "monitorButtons", self.__additional_components_view.findChild(QObject, "networkPrinterConnectButton"))
        self._application.addAdditionalComponent(
            "machinesDetailPane", self.__additional_components_view.findChild(QObject, "networkPrinterConnectionInfo"))

    def _onContainerAdded(self, container):
        # Add this action as a supported action to all machine definitions
        if isinstance(container, DefinitionContainer) and container.getMetaDataEntry(
                "type") == "machine" and container.getMetaDataEntry("supports_usb_connection"):
            self._application.getMachineActionManager(
            ).addSupportedAction(container.getId(), self.getKey())
