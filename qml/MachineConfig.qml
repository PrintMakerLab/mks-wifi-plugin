// Copyright (c) 2021
// MKS Plugin is released under the terms of the AGPLv3 or higher.

import UM 1.5 as UM
import Cura 1.0 as Cura

import QtQuick 6.0
import QtQuick.Controls 6.0
import QtQuick.Layouts 6.0
import QtQuick.Window 6.0

Cura.MachineAction {
    id: base
    anchors.fill: parent;

    UM.I18nCatalog { id: catalog; name:"mksplugin" }

    property var selectedPrinter: null

    property var connectedDevice: Cura.MachineManager.printerOutputDevices.length >= 1 ? Cura.MachineManager.printerOutputDevices[0] : null

    property var printerSupportScreenshots: manager.supportScreenshot()
    property var printerScreenshotSizesList: manager.getScreenshotOptions()

    // manager.getCurrentAddress() has no notify signal, bindings that use it read this as well
    property int connectionChanges: 0

    function connectPrinter() {
        if(base.selectedPrinter) {
            manager.mks_connect_printer(base.selectedPrinter);
            base.connectionChanges++;
            completed();
        }
    }

    function disconnectPrinter() {
        if(base.selectedPrinter) {
            if(manager.getCurrentAddress() == base.selectedPrinter)
            {
                manager.mks_disconnect_printer(base.selectedPrinter);
                base.connectionChanges++;
                completed();
            }
        }
    }

    ListModel {
        id: tabNameModel

        Component.onCompleted: update()

        function update() {
            clear()
            append({ name: catalog.i18nc("@title:tab", "Network settings") })
            append({ name: catalog.i18nc("@title:tab", "Preview settings") })
            append({ name: catalog.i18nc("@title:tab", "Advanced settings")})
        }
    }

    Cura.RoundedRectangle {
        anchors
        {
            top: tabBar.bottom
            topMargin: -UM.Theme.getSize("default_lining").height
            bottom: parent.bottom
            left: parent.left
            right: parent.right
        }
        cornerSide: Cura.RoundedRectangle.Direction.Down
        border.color: UM.Theme.getColor("lining")
        border.width: UM.Theme.getSize("default_lining").width
        radius: UM.Theme.getSize("default_radius").width
        color: UM.Theme.getColor("main_background")
        StackLayout {
            id: tabStack
            anchors.fill: parent

            currentIndex: tabBar.currentIndex

            Item {
                id: networkTab

                property int columnWidth: ((parent.width - 2 * UM.Theme.getSize("default_margin").width) / 2) | 0
                property int columnSpacing: 3 * screenScaleFactor

                property int labelWidth: (columnWidth * 2 / 3 - UM.Theme.getSize("default_margin").width * 2) | 0
                property int controlWidth: (columnWidth / 3) | 0
                property var labelFont: UM.Theme.getFont("default")

                Column {
                    id: networkUpperBlock
                    anchors
                    {
                        top: parent.top
                        left: parent.left
                        right: parent.right
                        bottom: parent.bottom
                        margins: UM.Theme.getSize("default_margin").width
                    }
                    spacing: UM.Theme.getSize("default_margin").width
                    width: parent.width

                    Row {
                        id: wifiSupportRow
                        anchors
                        {
                            left: parent.left
                            right: parent.right
                        }

                        UM.Label {
                            width: Math.round(parent.width * 0.5)
                            height: mksWifiSupport.height
                            verticalAlignment: Text.AlignVCenter
                            wrapMode: Text.WordWrap
                            text: catalog.i18nc("@label", "WiFi support")

                            enabled: mksSupport.checked
                        }
                        UM.CheckBox {
                            id: mksWifiSupport
                            checked: manager.WiFiSupportEnabled()

                            onCheckedChanged: {
                                if (!mksWifiSupport.checked) {
                                    manager.setMaxFilenameLen("")
                                    disconnectPrinter();
                                }
                            }

                            enabled: mksSupport.checked
                        }
                    }

                    Row {
                        id: printerControlRaw
                        width: parent.width
                        spacing: UM.Theme.getSize("default_margin").width

                        Cura.SecondaryButton {
                            id: addButton
                            height: UM.Theme.getSize("setting_control").height
                            text: catalog.i18nc("@action:button", "Add");
                            enabled: mksWifiSupport.checked;
                            onClicked:
                            {
                                manualPrinterDialog.showDialog("");
                            }
                        }

                        Cura.SecondaryButton {
                            id: editButton
                            height: UM.Theme.getSize("setting_control").height
                            text: catalog.i18nc("@action:button", "Edit")
                            enabled: mksWifiSupport.checked && base.selectedPrinter != null
                            onClicked:
                            {
                                manualPrinterDialog.showDialog(base.selectedPrinter);
                            }
                        }

                        Cura.SecondaryButton {
                            id: removeButton
                            height: UM.Theme.getSize("setting_control").height
                            text: catalog.i18nc("@action:button", "Remove")
                            enabled: mksWifiSupport.checked && base.selectedPrinter != null
                            onClicked: {
                                if (connectedDevice) {
                                    if (connectedDevice.address  == base.selectedPrinter) {
                                        disconnectPrinter();
                                    }
                                }
                                manager.removePrinter(base.selectedPrinter);
                            }
                        }
                    }

                    Cura.ScrollView {
                        id: objectListContainer
                        width: parent.width
                        height: networkUpperBlock.height - wifiSupportRow.height - printerControlRaw.height - updateIntervalRow.height - printerConnectRaw.height - UM.Theme.getSize("default_margin").width * 4

                        enabled: mksWifiSupport.checked;

                        ScrollBar.horizontal.policy: ScrollBar.AlwaysOff
                        ScrollBar.vertical.policy: ScrollBar.AsNeeded

                        ListView
                        {
                            id: listview
                            model: manager.foundDevices
                            width: parent.width
                            currentIndex: -1

                            onModelChanged: {
                                var printerAddress = manager.getCurrentAddress();
                                for(var i = 0; i < model.length; i++) {
                                    if(model[i] == printerAddress)
                                    {
                                        currentIndex = i;
                                        return
                                    }
                                }
                                currentIndex = -1;
                            }
                            onCurrentIndexChanged: {
                                base.selectedPrinter = listview.model[currentIndex];
                            }
                            Component.onCompleted: manager.startDiscovery()
                            
                            delegate: Rectangle {
                                height: childrenRect.height
                                color: ListView.isCurrentItem ? UM.Theme.getColor("background_3") : "transparent"
                                width: parent.width
                                Label
                                {
                                    anchors.left: parent.left
                                    anchors.leftMargin: UM.Theme.getSize("default_margin").width
                                    anchors.right: parent.right
                                    text: listview.model[index]
                                    color: objectListContainer.enabled ? UM.Theme.getColor("text") : UM.Theme.getColor("text_inactive")
                                    elide: Text.ElideRight
                                }

                                MouseArea {
                                    anchors.fill: parent;
                                    onClicked:
                                    {
                                        if(!parent.ListView.isCurrentItem)
                                        {
                                            parent.ListView.view.currentIndex = index;
                                        }
                                    }
                                }
                            }
                        }
                    }

                    Row {
                        id: updateIntervalRow
                        anchors
                        {
                            left: parent.left
                            right: parent.right
                        }

                        UM.Label {
                            width: Math.round(parent.width * 0.5)
                            height: Math.max(updateIntervalInput.height, implicitHeight)
                            verticalAlignment: Text.AlignVCenter
                            wrapMode: Text.WordWrap
                            text: catalog.i18nc("@label", "Connection update interval in seconds (1..60, 2 by default, -1 to turn off automatic reconnection)")

                            enabled: mksWifiSupport.checked
                        }
                        Cura.TextField {
                            id: updateIntervalInput
                            width: Math.round(parent.width * 0.5) - UM.Theme.getSize("default_margin").width
                            maximumLength: 2
                            validator: RegularExpressionValidator
                            {
                                regularExpression: /^(?:-1|[1-9]|[1-5][0-9]|60)$/
                            }

                            text: manager.getUpdateInterval()

                            onEditingFinished: {
                                manager.setUpdateInterval(updateIntervalInput.text)
                            }
                            // Closing the window does not end the editing. Cura destroys the page
                            // afterwards, and the typed value would be lost.
                            Window.onVisibilityChanged: {
                                if (Window.visibility == Window.Hidden && acceptableInput) {
                                    manager.setUpdateInterval(updateIntervalInput.text)
                                }
                            }
                            // Qt does not report the end of editing for an invalid text
                            onActiveFocusChanged: {
                                if (!activeFocus && !acceptableInput) {
                                    text = manager.getUpdateInterval()
                                }
                            }

                            enabled: mksWifiSupport.checked
                        }
                    }

                    Row {
                        id: printerConnectRaw
                        width: parent.width
                        spacing: UM.Theme.getSize("default_margin").width

                        Cura.SecondaryButton {
                            id: connectbtn
                            height: UM.Theme.getSize("setting_control").height
                            text: catalog.i18nc("@action:button", "Connect")
                            enabled: {
                                if (!mksWifiSupport.checked) {
                                    return false
                                }
                                if (base.selectedPrinter) {
                                    if (connectedDevice != null) {
                                        if (connectedDevice.address  != base.selectedPrinter) {
                                            return true
                                        }else{
                                            return false
                                        }
                                    } else {
                                        return true
                                    }
                                }
                                return false
                            }
                            onClicked: {
                                connectPrinter()
                            }
                        }

                        Cura.SecondaryButton {
                            id: disconnectbtn
                            height: UM.Theme.getSize("setting_control").height
                            text: catalog.i18nc("@action:button", "Disconnect")
                            enabled: {
                                if (!mksWifiSupport.checked) {
                                    return false
                                }
                                if (base.selectedPrinter && base.connectionChanges >= 0) {
                                    // The device is gone for a moment while the plugin reconnects
                                    if (connectedDevice == null || connectedDevice.address == base.selectedPrinter) {
                                        return manager.getCurrentAddress() == base.selectedPrinter
                                    }
                                }
                                return false
                            }
                            onClicked: disconnectPrinter()
                        }
                    }
                }
            }

            Item {
                id: screenshotTab

                Column {
                    id: screenshotUpperBlock
                    anchors
                    {
                        top: parent.top
                        left: parent.left
                        right: parent.right
                        margins: UM.Theme.getSize("default_margin").width
                    }
                    spacing: UM.Theme.getSize("default_margin").width
                    width: parent.width

                    Row {
                        anchors
                        {
                            left: parent.left
                            right: parent.right
                        }

                        UM.Label {
                            width: Math.round(parent.width * 0.5)
                            height: mksScreenshotSupport.height
                            verticalAlignment: Text.AlignVCenter
                            wrapMode: Text.WordWrap
                            text: catalog.i18nc("@label", "Screenshot support")

                            enabled: mksSupport.checked
                        }
                        UM.CheckBox {
                            id: mksScreenshotSupport
                            checked: printerSupportScreenshots

                            onCheckedChanged: {
                                if (!mksScreenshotSupport.checked) {
                                    manager.setSimage("")
                                    manager.setGimage("")
                                    manager.setScreenshotIndex("")
                                }
                                simageTextInput.text = manager.getSimage()
                                gimageTextInput.text = manager.getGimage()
                                screenshotComboBox.currentIndex = manager.getScreenshotIndex()
                            }

                            enabled: mksSupport.checked
                        }
                    }

                    Row {
                        anchors
                        {
                            left: parent.left
                            right: parent.right
                        }

                        UM.Label {
                            width: Math.round(parent.width * 0.5)
                            height: screenshotComboBox.height
                            verticalAlignment: Text.AlignVCenter
                            wrapMode: Text.WordWrap
                            text: catalog.i18nc("@label", "Printer model")

                            enabled: mksScreenshotSupport.checked
                        }
                        Cura.ComboBox {
                            id: screenshotComboBox
                            width: Math.round(parent.width * 0.5) - UM.Theme.getSize("default_margin").width
                            height: mksSupport.height

                            textRole: "key"

                            model: printerScreenshotSizesList

                            onCurrentIndexChanged:
                            {
                                if (mksScreenshotSupport.checked) {
                                    var currentValue = model[screenshotComboBox.currentIndex].key
                                    if (currentValue != catalog.i18nc("@label", "Custom")){
                                        var settings = manager.getScreenshotSettings(currentValue)
                                        manager.setSimage(settings.simage)
                                        manager.setGimage(settings.gimage)
                                        manager.setPreviewEncodeSettings(settings.encoded)
                                    }
                                    simageTextInput.text = manager.getSimage()
                                    gimageTextInput.text = manager.getGimage()
                                    manager.setScreenshotIndex(currentIndex)
                                }
                            }
                            enabled: mksScreenshotSupport.checked
                        }
                    }

                    Row {
                        anchors
                        {
                            left: parent.left
                            right: parent.right
                        }

                        UM.Label {
                            width: Math.round(parent.width * 0.5)
                            height: simageTextInput.height
                            verticalAlignment: Text.AlignVCenter
                            wrapMode: Text.WordWrap
                            text: catalog.i18nc("@label", "Simage")

                            enabled: mksScreenshotSupport.checked
                        }
                        Cura.TextField {
                            id: simageTextInput
                            width: Math.round(parent.width * 0.5) - UM.Theme.getSize("default_margin").width
                            maximumLength: 5
                            validator: RegularExpressionValidator {
                                regularExpression: /[0-9]*/
                            }

                            text: manager.getSimage()

                            onEditingFinished: {
                                if (mksScreenshotSupport.checked) {
                                    manager.setSimage(simageTextInput.text)
                                }
                            }

                            enabled: {
                                if (mksScreenshotSupport.checked) {
                                    if (screenshotComboBox.currentText == catalog.i18nc("@label", "Custom")) {
                                        return true
                                    }
                                }
                                return false
                            }
                        }
                    }

                    Row {
                        anchors
                        {
                            left: parent.left
                            right: parent.right
                        }

                        UM.Label {
                            width: Math.round(parent.width * 0.5)
                            height: gimageTextInput.height
                            verticalAlignment: Text.AlignVCenter
                            wrapMode: Text.WordWrap
                            text: catalog.i18nc("@label", "Gimage")

                            enabled: mksScreenshotSupport.checked
                        }
                        Cura.TextField {
                            id: gimageTextInput
                            width: Math.round(parent.width * 0.5) - UM.Theme.getSize("default_margin").width
                            maximumLength: 5
                            validator: RegularExpressionValidator {
                                regularExpression: /[0-9]*/
                            }

                            text: manager.getGimage()

                            onEditingFinished: {
                                if (mksScreenshotSupport.checked) {
                                    manager.setGimage(gimageTextInput.text)
                                }
                            }

                            enabled: {
                                if (mksScreenshotSupport.checked) {
                                    if (screenshotComboBox.currentText == catalog.i18nc("@label", "Custom")) {
                                        return true
                                    }
                                }
                                return false
                            }
                        }
                    }
                }
            }

            Item {
                id: settingsTab

                Column {
                    id: settingsUpperBlock
                    anchors
                    {
                        top: parent.top
                        left: parent.left
                        right: parent.right
                        bottom: parent.bottom
                        margins: UM.Theme.getSize("default_margin").width
                    }
                    spacing: UM.Theme.getSize("default_margin").width
                    width: parent.width

                    Row {
                        anchors
                        {
                            left: parent.left
                            right: parent.right
                        }

                        UM.Label {
                            width: Math.round(parent.width * 0.5)
                            height: maxFilenameLenInput.height
                            verticalAlignment: Text.AlignVCenter
                            wrapMode: Text.WordWrap
                            text: catalog.i18nc("@label", "Maximum file name length (0..255, 30 by default)")

                            enabled: mksSupport.checked
                        }
                        Cura.TextField {
                            id: maxFilenameLenInput
                            width: Math.round(parent.width * 0.5) - UM.Theme.getSize("default_margin").width
                            maximumLength: 3
                            validator: RegularExpressionValidator
                            {
                                regularExpression: /^\s*$|^(?:[0-1]?[0-9]?[0-9]|2?[0-4]?[0-9]|25[0-5])$/
                            }

                            text: manager.getMaxFilenameLen()

                            onEditingFinished: {
                                manager.setMaxFilenameLen(maxFilenameLenInput.text)
                            }

                            enabled: mksSupport.checked
                        }
                    }

                    Row {
                        anchors
                        {
                            left: parent.left
                            right: parent.right
                        }

                        UM.Label {
                            width: Math.round(parent.width * 0.5)
                            height: autoFileRenaming.height
                            verticalAlignment: Text.AlignVCenter
                            wrapMode: Text.WordWrap
                            text: catalog.i18nc("@label", "Auto file renaming (if name is too long or already exists)")

                            enabled: mksSupport.checked
                        }
                        UM.CheckBox {
                            id: autoFileRenaming
                            checked: manager.isAutoFileRenamingEnabled()

                            onCheckedChanged: {
                                manager.setAutoFileRenaming(autoFileRenaming.checked)
                            }

                            enabled: mksSupport.checked
                        }
                    }

                    Row {
                        anchors
                        {
                            left: parent.left
                            right: parent.right
                        }

                        UM.Label {
                            width: Math.round(parent.width * 0.5)
                            height: printAutostart.height
                            verticalAlignment: Text.AlignVCenter
                            wrapMode: Text.WordWrap
                            text: catalog.i18nc("@label", "Start printing after file upload")

                            enabled: mksSupport.checked
                        }
                        UM.CheckBox {
                            id: printAutostart
                            checked: manager.isPrintAutostartEnabled()

                            onCheckedChanged: {
                                manager.setPrintAutostart(printAutostart.checked)
                            }

                            enabled: mksSupport.checked
                        }
                    }

                    Row {
                        anchors
                        {
                            left: parent.left
                            right: parent.right
                        }

                        UM.Label {
                            width: Math.round(parent.width * 0.5)
                            height: monitorTabAutoOpen.height
                            verticalAlignment: Text.AlignVCenter
                            wrapMode: Text.WordWrap
                            text: catalog.i18nc("@label", "Switch to Monitor Tab after file upload")

                            enabled: mksSupport.checked
                        }
                        UM.CheckBox {
                            id: monitorTabAutoOpen
                            checked: manager.isMonitorTabAutoOpenEnabled()

                            onCheckedChanged: {
                                manager.setMonitorTabAutoOpen(monitorTabAutoOpen.checked)
                            }

                            enabled: mksSupport.checked
                        }
                    }

                    Row {
                        anchors
                        {
                            left: parent.left
                            right: parent.right
                        }

                        UM.Label {
                            width: Math.round(parent.width * 0.5)
                            height: debugLog.height
                            verticalAlignment: Text.AlignVCenter
                            wrapMode: Text.WordWrap
                            text: catalog.i18nc("@label", "Log printer communication (for troubleshooting)")

                            enabled: mksSupport.checked
                        }
                        UM.CheckBox {
                            id: debugLog
                            checked: manager.isDebugLogEnabled()

                            onCheckedChanged: {
                                manager.setDebugLog(debugLog.checked)
                            }

                            enabled: mksSupport.checked
                        }
                    }

                    //camera view (experimental), begining
                    Row {
                        anchors
                        {
                            left: parent.left
                            right: parent.right
                        }
                        UM.Label {
                            width: Math.round(parent.width * 0.5)
                            height: monitorTabAutoOpen.height
                            verticalAlignment: Text.AlignVCenter
                            wrapMode: Text.WordWrap
                            text: catalog.i18nc("@label", "Camera view (experimental feature)")

                            enabled: mksSupport.checked
                        }
                        UM.CheckBox {
                            id: isCameraView
                            checked: manager.isCameraViewEnabled()

                            onCheckedChanged: {
                                manager.setCameraViewEnable(isCameraView.checked)
                            }

                            enabled: mksSupport.checked
                        }
                    }
                    Row {
                        anchors
                        {
                            left: parent.left
                            right: parent.right
                        }
                        UM.Label {
                            width: Math.round(parent.width * 0.5)
                            height: monitorTabAutoOpen.height
                            verticalAlignment: Text.AlignVCenter
                            wrapMode: Text.WordWrap
                            text: catalog.i18nc("@label", "Camera URL (MJPG-streamer stream URL)")

                            enabled: isCameraView.checked
                        }
                        Cura.TextField {
                            id: cameraUrl
                            width: Math.round(parent.width * 0.5) - UM.Theme.getSize("default_margin").width
                            maximumLength: 1024
                            validator: RegularExpressionValidator
                            {
                                //Empty string or URL begins with http:// or https://
                                regularExpression: /^$|(^((?:http:\/\/)|(?:https:\/\/))\S{0,}$)/
                            }

                            text: manager.getCameraUrl()

                            onEditingFinished: {
                                manager.setCameraUrl(cameraUrl.text)
                            }

                            enabled: isCameraView.checked
                        }
                    }
                    Row {
                        anchors
                        {
                            left: parent.left
                            right: parent.right
                        }
                        UM.Label {
                            width: Math.round(parent.width * 0.5)
                            height: monitorTabAutoOpen.height
                            verticalAlignment: Text.AlignVCenter
                            wrapMode: Text.WordWrap
                            text: catalog.i18nc("@label", "Camera video zoom (1.0 by default)")

                            enabled: isCameraView.checked
                        }
                        Cura.TextField {
                            id: cameraVideoZoom
                            width: Math.round(parent.width * 0.5) - UM.Theme.getSize("default_margin").width
                            maximumLength: 3
                            validator: RegularExpressionValidator
                            {
                                regularExpression: /^(?:[0-9]).(?:[0-9])$/
                            }

                            text: manager.getCameraVideoZoom()

                            onEditingFinished: {
                                manager.setCameraVideoZoom(cameraVideoZoom.text)
                            }

                            enabled: isCameraView.checked
                        }
                    }
                    //camera view (experimental), end
                }
            }
        }
    }

    Row {
        id: headerRow
        anchors.top: parent.top
        anchors.left: parent.left
        anchors.leftMargin: UM.Theme.getSize("default_margin").width
        width: parent.width
        spacing: UM.Theme.getSize("default_margin").height

        UM.Label {
            width: Math.round(parent.width * 0.5) - UM.Theme.getSize("default_margin").width * 2
            height: mksSupport.height
            verticalAlignment: Text.AlignVCenter
            wrapMode: Text.WordWrap 
            text: catalog.i18nc("@label", "MKS WiFi Plugin is active for this printer")
        }

        UM.CheckBox {
            id: mksSupport
            checked: manager.pluginEnabled()

            onCheckedChanged: {
                if (mksSupport.checked) {
                    manager.pluginEnable()
                } else {
                    mksWifiSupport.checked = false
                    mksScreenshotSupport.checked = false
                    manager.pluginDisable()
                    updateIntervalInput.text = manager.getUpdateInterval()
                    debugLog.checked = false
                }
            }
        }
    }

    UM.TabRow {
        id: tabBar
        anchors.top: headerRow.bottom
        anchors.topMargin: UM.Theme.getSize("default_margin").height
        width: parent.width
        Repeater {
            model: tabNameModel
            delegate: UM.TabRowButton
            {
                text: model.name
            }
        }
    }

    UM.Dialog {
        id: manualPrinterDialog
        property var prevAddress: ""
        property alias addressText: addressField.text

        title: catalog.i18nc("@title:window", "Adding a new printer")

        minimumWidth: 450 * screenScaleFactor
        minimumHeight: 150 * screenScaleFactor
        width: minimumWidth
        height: minimumHeight

        signal showDialog(string address)
        onShowDialog: {

            prevAddress = address;
            addressText = address;
            addressField.selectAll();
            addressField.focus = true;

            manualPrinterDialog.show();
        }

        onAccepted: {
            manager.setPrinter(prevAddress, addressText)
        }

        Cura.RoundedRectangle {
            anchors.fill: parent
            cornerSide: Cura.RoundedRectangle.Direction.Down
            border.color: UM.Theme.getColor("lining")
            border.width: UM.Theme.getSize("default_lining").width
            radius: UM.Theme.getSize("default_radius").width
            color: UM.Theme.getColor("main_background")

            Column {
                anchors
                {
                    top: parent.top
                    left: parent.left
                    right: parent.right
                    bottom: parent.bottom
                    margins: UM.Theme.getSize("default_margin").width
                }
                spacing: UM.Theme.getSize("default_margin").height

                UM.Label {
                    text: catalog.i18nc("@alabel","Enter the IP address or hostname of your printer on the network.")
                    width: parent.width
                    wrapMode: Text.WordWrap
                }

                Cura.TextField {
                    id: addressField
                    width: parent.width
                    maximumLength: 256
                    validator: RegularExpressionValidator
                    {
                        regularExpression: /[a-zA-Z0-9\.\-\_\:]*/
                    }
                }

                Row {
                    anchors.right: parent.right
                    spacing: UM.Theme.getSize("default_margin").height

                    Cura.SecondaryButton {
                        text: catalog.i18nc("@action:button","Cancel")
                        onClicked: {
                            manualPrinterDialog.reject()
                            manualPrinterDialog.hide()
                        }
                    }

                    Cura.PrimaryButton {
                        text: catalog.i18nc("@action:button", "OK")
                        onClicked: {
                            manualPrinterDialog.accept()
                            manualPrinterDialog.hide()
                        }
                        enabled: manualPrinterDialog.addressText.trim() != ""
                    }
                }
            }
        }
    }
}
