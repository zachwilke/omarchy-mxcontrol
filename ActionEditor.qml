import QtQuick
import QtQuick.Controls
import qs.Commons
import qs.Ui
import "Model.js" as Model

Column {
  id: editor
  property var service: null
  property var device: null
  readonly property string deviceId: device ? String(device.id) : ""
  property var controls: []
  property string control: ""
  property string scope: ""
  property bool customScope: false
  property bool recording: false
  property string mode: "shortcut"
  property string steps: "CTRL+c"
  property var directions: ({ up: "", down: "", left: "", right: "" })
  property string menuVerb: "toggle"
  property string menuRoute: "root"
  property string menuCustomRoute: ""
  property string commandId: ""
  property string launchTarget: "browser"
  property string launchUrl: ""
  property string sequenceText: ""
  readonly property var supported: controls.filter(function(c) { return !!c.divert })
  readonly property var selected: supported.filter(function(c) { return c.key === editor.control })[0] || null
  readonly property bool gestureCapable: !!selected && (selected.divert.choices || []).some(function(c) { return Number(c.id) === 2 })
  readonly property var presets: editor.control ? Model.controlPresets(device, editor.selected || { key: editor.control }) : []
  readonly property var assignments: (service.actions || []).filter(function(r) { return device && r.device === String(device.id) })
  readonly property color muted: Qt.alpha(Color.foreground, 0.65)
  readonly property bool active: device && ((service.actionRuntime || {}).activeDevices || []).indexOf(String(device.id)) !== -1
  readonly property var actionOptions: (service && service.actionOptions) ? service.actionOptions : ({ commands: [], launchers: [], menuRoutes: [] })
  readonly property var routeOptions: {
    var labels = { root: "Root (apps)", system: "System", theme: "Theme", keybindings: "Keybindings", region: "Region", about: "About" }
    var routes = (actionOptions.menuRoutes || []).map(function(route) {
      return { value: String(route), label: labels[String(route)] || String(route) }
    })
    if (routes.length === 0) {
      routes = ["root", "system", "theme", "keybindings", "region", "about"].map(function(route) {
        return { value: route, label: labels[route] || route }
      })
    }
    routes.push({ value: "__custom__", label: "Custom route…" })
    return routes
  }
  readonly property var modeOptions: {
    var options = [{ value: "shortcut", label: "Shortcut / sequence" }]
    if (editor.gestureCapable) options.push({ value: "gesture", label: "Directional gestures" })
    options.push({ value: "menu", label: "Omarchy menu" })
    options.push({ value: "command", label: "Omarchy command" })
    options.push({ value: "launch", label: "Launch app" })
    options.push({ value: "sequence", label: "Action sequence" })
    return options
  }
  readonly property var commandOptions: [{ value: "", label: "Choose a command" }].concat((actionOptions.commands || []).map(function(item) {
    return { value: String(item.value), label: String(item.label) }
  }))
  readonly property var launchOptions: (actionOptions.launchers || []).map(function(item) {
    return { value: String(item.value), label: String(item.label) }
  })
  readonly property bool canSave: {
    if (!editor.control || !editor.service || !editor.service.hidppReady) return false
    if (editor.mode === "menu") {
      if (editor.menuVerb === "close") return true
      return editor.menuRoute !== "__custom__" || editor.menuCustomRoute.trim() !== ""
    }
    if (editor.mode === "command") return editor.commandId !== ""
    if (editor.mode === "launch") return editor.launchTarget !== "" && (editor.launchTarget !== "webapp" || editor.launchUrl.trim() !== "")
    if (editor.mode === "sequence") return editor.sequenceText.trim() !== ""
    return editor.steps.trim() !== ""
  }
  spacing: Style.space(16)
  onDeviceIdChanged: {
    control = ""; scope = ""; customScope = false; recording = false; mode = "shortcut"
    steps = "CTRL+c"; directions = ({ up: "", down: "", left: "", right: "" })
    menuVerb = "toggle"; menuRoute = "root"; menuCustomRoute = ""
    commandId = ""; launchTarget = "browser"; launchUrl = ""; sequenceText = ""
  }

  Keys.onPressed: function(event) {
    if (!recording) return
    event.accepted = true
    if (event.key === Qt.Key_Escape) { recording = false; return }
    if ([Qt.Key_Control, Qt.Key_Shift, Qt.Key_Alt, Qt.Key_Meta].indexOf(event.key) >= 0) return
    var special = ({})
    special[Qt.Key_Return] = "Return"; special[Qt.Key_Enter] = "Return"
    special[Qt.Key_Tab] = "Tab"; special[Qt.Key_Backspace] = "BackSpace"
    special[Qt.Key_Delete] = "Delete"; special[Qt.Key_Space] = "space"
    special[Qt.Key_Left] = "Left"; special[Qt.Key_Right] = "Right"
    special[Qt.Key_Up] = "Up"; special[Qt.Key_Down] = "Down"
    special[Qt.Key_Home] = "Home"; special[Qt.Key_End] = "End"
    special[Qt.Key_PageUp] = "Prior"; special[Qt.Key_PageDown] = "Next"
    var key = special[event.key] || ""
    if (!key && event.key >= Qt.Key_F1 && event.key <= Qt.Key_F12) key = "F" + (event.key - Qt.Key_F1 + 1)
    if (!key && ((event.key >= Qt.Key_A && event.key <= Qt.Key_Z) || (event.key >= Qt.Key_0 && event.key <= Qt.Key_9))) key = String.fromCharCode(event.key).toLowerCase()
    if (!key) return
    var mods = []
    if (event.modifiers & Qt.ControlModifier) mods.push("CTRL")
    if (event.modifiers & Qt.AltModifier) mods.push("ALT")
    if (event.modifiers & Qt.ShiftModifier) mods.push("SHIFT")
    if (event.modifiers & Qt.MetaModifier) mods.push("SUPER")
    steps = mods.concat([key]).join("+")
    recording = false
  }

  function edit(row) {
    control = row.control
    scope = row.app || ""
    customScope = !!row.app && (service.applications || []).indexOf(row.app) < 0
    mode = row.mode || "shortcut"
    steps = row.shortcut || ""
    directions = Object.assign({ up: "", down: "", left: "", right: "" }, row.gestures || {})
    menuVerb = row.verb || "toggle"
    var route = row.route || "root"
    var known = ["root", "system", "theme", "keybindings", "region", "about"]
    if (known.indexOf(route) >= 0 || (actionOptions.menuRoutes || []).indexOf(route) >= 0) {
      menuRoute = route
      menuCustomRoute = ""
    } else {
      menuRoute = "__custom__"
      menuCustomRoute = route
    }
    commandId = row.command || ""
    launchTarget = row.target || "browser"
    launchUrl = row.url || ""
    sequenceText = Model.stepsText(row.steps)
  }

  function save() {
    var payload = { device: String(device.id), control: editor.control, app: editor.scope.trim(), mode: editor.mode }
    if (editor.mode === "shortcut") {
      payload.shortcut = editor.steps
    } else if (editor.mode === "gesture") {
      payload.shortcut = editor.steps
      payload.gestures = editor.directions
    } else if (editor.mode === "menu") {
      payload.verb = editor.menuVerb
      payload.route = editor.menuRoute === "__custom__" ? editor.menuCustomRoute.trim() : editor.menuRoute
    } else if (editor.mode === "command") {
      payload.command = editor.commandId
    } else if (editor.mode === "launch") {
      payload.target = editor.launchTarget
      payload.url = editor.launchTarget === "webapp" ? editor.launchUrl.trim() : ""
    } else if (editor.mode === "sequence") {
      payload.sequence = editor.sequenceText
    }
    service.saveAction(payload)
  }

  function applyPreset(preset) {
    if (!preset) return
    mode = preset.mode || "shortcut"
    if (mode === "menu") {
      menuVerb = preset.verb || "toggle"
      var route = preset.route || "root"
      var known = ["root", "system", "theme", "keybindings", "region", "about"]
      if (known.indexOf(route) >= 0 || (actionOptions.menuRoutes || []).indexOf(route) >= 0) {
        menuRoute = route
        menuCustomRoute = ""
      } else {
        menuRoute = "__custom__"
        menuCustomRoute = route
      }
    } else if (mode === "command") {
      commandId = preset.command || ""
    } else if (mode === "launch") {
      launchTarget = preset.target || "browser"
      launchUrl = preset.url || ""
    } else if (mode === "sequence") {
      sequenceText = Model.stepsText(preset.steps || [])
    } else if (mode === "gesture") {
      steps = preset.shortcut || ""
      directions = Object.assign({ up: "", down: "", left: "", right: "" }, preset.gestures || {})
    } else {
      steps = preset.shortcut || ""
    }
  }

  Text {
    width: parent.width
    text: "Shortcuts & actions"
    color: Color.foreground
    font.family: Style.font.family
    font.pixelSize: Style.font.subtitle
    font.bold: true
  }
  Text {
    width: parent.width
    text: "Give a button a shortcut, four directional gestures, a built-in Omarchy action, or a mixed sequence. Add an app override after saving its All apps action."
    color: editor.muted
    font.family: Style.font.family
    font.pixelSize: Style.font.bodySmall
    wrapMode: Text.WordWrap
  }
  Text {
    visible: !!((service.actionRuntime || {}).error)
    width: parent.width
    text: (service.actionRuntime || {}).error || ""
    textFormat: Text.PlainText
    color: Color.urgent
    font.family: Style.font.family
    font.pixelSize: Style.font.bodySmall
    wrapMode: Text.WordWrap
  }
  Text {
    visible: supported.length === 0
    width: parent.width
    text: "This device does not expose buttons that can run software actions."
    color: editor.muted
    font.family: Style.font.family
    font.pixelSize: Style.font.bodySmall
    wrapMode: Text.WordWrap
  }
  Column {
    visible: editor.supported.length > 0
    width: parent.width
    spacing: Style.space(14)
    Dropdown {
      width: parent.width
      label: "Control"
      value: editor.control
      options: [{ value: "", label: "Choose a button or key" }].concat(editor.supported.map(function(c) { return { value: c.key, label: Model.controlLabel(device, c) } }))
      onChanged: function(value) {
        editor.control = value
        if (editor.mode === "gesture" && !editor.gestureCapable) editor.mode = "shortcut"
      }
    }
    Dropdown {
      width: parent.width
      label: "Application"
      value: editor.customScope ? "__custom__" : editor.scope
      options: [{value: "", label: "All apps"}].concat((service.applications || []).map(function(a) { return {value: a, label: a} })).concat([{value: "__custom__", label: "Another app…"}])
      onChanged: function(value) { editor.customScope = value === "__custom__"; editor.scope = editor.customScope ? "" : value }
    }
    TextField {
      visible: editor.customScope
      width: parent.width
      placeholderText: "Hyprland app class, e.g. chromium"
      text: editor.scope
      onTextEdited: editor.scope = text
      Accessible.name: "Application class; leave blank for All apps"
    }
    ButtonGroup {
      width: parent.width
      options: editor.modeOptions
      value: editor.mode
      onChanged: function(value) { editor.mode = value }
    }

    Column {
      visible: editor.presets.length > 0
      width: parent.width
      spacing: Style.space(6)
      Text {
        width: parent.width
        text: "Presets for this button"
        color: Color.foreground
        font.family: Style.font.family
        font.pixelSize: Style.font.caption
        font.bold: true
      }
      Flow {
        width: parent.width
        spacing: Style.space(6)
        Repeater {
          model: editor.presets
          Button {
            required property var modelData
            text: modelData.label
            bordered: true
            focusable: true
            onClicked: editor.applyPreset(modelData)
          }
        }
      }
      Text {
        width: parent.width
        text: "Clicking a preset fills the fields below. Review and choose Save assignment to apply it."
        color: editor.muted
        font.family: Style.font.family
        font.pixelSize: Style.font.caption
        wrapMode: Text.WordWrap
      }
    }

    Column {
      visible: editor.mode === "menu"
      width: parent.width
      spacing: Style.space(10)
      Dropdown {
        width: parent.width
        label: "Menu action"
        value: editor.menuVerb
        options: [
          { value: "toggle", label: "Toggle (open or close)" },
          { value: "summon", label: "Always open" },
          { value: "close", label: "Close" }
        ]
        onChanged: function(value) { editor.menuVerb = value }
      }
      Dropdown {
        visible: editor.menuVerb !== "close"
        width: parent.width
        label: "Route"
        value: editor.menuRoute
        options: editor.routeOptions
        onChanged: function(value) { editor.menuRoute = value }
      }
      TextField {
        visible: editor.menuVerb !== "close" && editor.menuRoute === "__custom__"
        width: parent.width
        placeholderText: "Route, e.g. appearance.theme"
        text: editor.menuCustomRoute
        onTextEdited: editor.menuCustomRoute = text
      }
      Text {
        width: parent.width
        text: "Uses the Omarchy menu plugin directly, so it works without a focused window. Pick a route to open a submenu."
        color: editor.muted
        font.family: Style.font.family
        font.pixelSize: Style.font.bodySmall
        wrapMode: Text.WordWrap
      }
    }

    Column {
      visible: editor.mode === "command"
      width: parent.width
      spacing: Style.space(10)
      Dropdown {
        width: parent.width
        label: "Omarchy command"
        value: editor.commandId
        options: editor.commandOptions
        onChanged: function(value) { editor.commandId = value }
      }
      Text {
        width: parent.width
        text: "Runs a built-in Omarchy command. Arbitrary shell commands are not available here."
        color: editor.muted
        font.family: Style.font.family
        font.pixelSize: Style.font.bodySmall
        wrapMode: Text.WordWrap
      }
    }

    Column {
      visible: editor.mode === "launch"
      width: parent.width
      spacing: Style.space(10)
      Dropdown {
        width: parent.width
        label: "App"
        value: editor.launchTarget
        options: editor.launchOptions
        onChanged: function(value) { editor.launchTarget = value }
      }
      TextField {
        visible: editor.launchTarget === "webapp"
        width: parent.width
        placeholderText: "https://example.com"
        text: editor.launchUrl
        onTextEdited: editor.launchUrl = text
        Accessible.name: "Web app URL"
      }
      Text {
        width: parent.width
        text: "Launches through Omarchy's own launcher, so the default browser, terminal, and web-app handling stay consistent."
        color: editor.muted
        font.family: Style.font.family
        font.pixelSize: Style.font.bodySmall
        wrapMode: Text.WordWrap
      }
    }

    Column {
      visible: editor.mode === "sequence"
      width: parent.width
      spacing: Style.space(10)
      Text {
        width: parent.width
        text: "One action per line. Prefix menu, command, or launch; a line without a prefix is a shortcut."
        color: editor.muted
        font.family: Style.font.family
        font.pixelSize: Style.font.bodySmall
        wrapMode: Text.WordWrap
      }
      TextArea {
        width: parent.width
        implicitHeight: Style.space(110)
        text: editor.sequenceText
        onTextChanged: if (activeFocus) editor.sequenceText = text
        placeholderText: "CTRL+c\nmenu toggle system\ncommand nightlight-toggle\nlaunch browser\nlaunch webapp https://youtube.com"
        wrapMode: TextEdit.Wrap
        color: Color.foreground
        placeholderTextColor: editor.muted
        selectionColor: Qt.alpha(Color.accent, 0.35)
        font.family: Style.font.family
        font.pixelSize: Style.font.body
        padding: Style.space(12)
        background: Rectangle {
          color: Qt.alpha(Color.foreground, 0.035)
          border.color: parent.activeFocus ? Color.accent : Qt.alpha(Color.foreground, 0.18)
          radius: Style.cornerRadius
        }
        Accessible.name: "Action sequence"
      }
      Text {
        width: parent.width
        text: "Examples: menu toggle theme · command screenshot-region · launch terminal. Shortcut steps still target the window focused when the action starts."
        color: editor.muted
        font.family: Style.font.family
        font.pixelSize: Style.font.caption
        wrapMode: Text.WordWrap
      }
    }

    Text {
      visible: editor.mode === "shortcut" || editor.mode === "gesture"
      text: editor.mode === "gesture" ? "Click action" : "Shortcut steps"
      color: editor.muted
      font.family: Style.font.family
      font.pixelSize: Style.font.caption
    }
    TextArea {
      visible: editor.mode === "shortcut" || editor.mode === "gesture"
      width: parent.width
      implicitHeight: Style.space(76)
      text: editor.steps
      onTextChanged: if (activeFocus) editor.steps = text
      placeholderText: editor.mode === "gesture" ? "CTRL+c\nOne shortcut or action per line" : "CTRL+c\nOne shortcut per line, up to 8 steps"
      wrapMode: TextEdit.Wrap
      color: Color.foreground
      placeholderTextColor: editor.muted
      selectionColor: Qt.alpha(Color.accent, 0.35)
      font.family: Style.font.family
      font.pixelSize: Style.font.body
      padding: Style.space(12)
      background: Rectangle {
        color: Qt.alpha(Color.foreground, 0.035)
        border.color: parent.activeFocus ? Color.accent : Qt.alpha(Color.foreground, 0.18)
        radius: Style.cornerRadius
      }
      Accessible.name: "Shortcut steps"
    }
    Button {
      visible: editor.mode === "shortcut" || editor.mode === "gesture"
      text: editor.recording ? "Press a shortcut · Esc to cancel" : "Record shortcut"
      bordered: true
      focusable: true
      selected: editor.recording
      onClicked: { editor.recording = !editor.recording; if (editor.recording) editor.forceActiveFocus() }
    }
    Flow {
      visible: editor.mode === "shortcut" || editor.mode === "gesture"
      width: parent.width
      spacing: Style.space(6)
      Repeater {
        model: [{label: "Copy", value: "CTRL+c"}, {label: "Paste", value: "CTRL+v"}, {label: "Undo", value: "CTRL+z"}, {label: "Back", value: "ALT+Left"}, {label: "Next tab", value: "CTRL+Tab"}]
        Button {
          required property var modelData
          text: modelData.label
          bordered: true
          focusable: true
          onClicked: editor.steps = modelData.value
        }
      }
    }
    Grid {
      visible: editor.mode === "gesture"
      width: parent.width
      columns: width > Style.space(500) ? 2 : 1
      spacing: Style.space(10)
      Repeater {
        model: ["up", "down", "left", "right"]
        Column {
          required property string modelData
          width: (parent.width - (parent.columns - 1) * parent.spacing) / parent.columns
          spacing: Style.space(5)
          Text {
            text: "Move " + modelData
            color: editor.muted
            font.family: Style.font.family
            font.pixelSize: Style.font.caption
          }
          TextField {
            width: parent.width
            text: editor.directions[modelData] || ""
            placeholderText: "Shortcut or action"
            onTextEdited: {
              var next = Object.assign({}, editor.directions)
              next[modelData] = text
              editor.directions = next
            }
            Accessible.name: "Gesture " + modelData
          }
        }
      }
    }
    Row {
      width: parent.width
      spacing: Style.space(12)
      Button {
        text: "Save assignment"
        bordered: true
        focusable: true
        enabled: editor.canSave
        opacity: enabled ? 1 : 0.4
        onClicked: editor.save()
      }
      Text {
        anchors.verticalCenter: parent.verticalCenter
        text: editor.active ? "● Actions running" : "Starts when saved"
        color: editor.active ? Color.accent : editor.muted
        font.family: Style.font.family
        font.pixelSize: Style.font.caption
      }
    }
  }
  Text {
    width: parent.width
    text: "Shortcuts go to the focused app. Gestures run on release; small movements count as a click. Leave a direction empty to do nothing."
    color: editor.muted
    font.family: Style.font.family
    font.pixelSize: Style.font.caption
    wrapMode: Text.WordWrap
  }
  Repeater {
    model: editor.assignments
    Rectangle {
      required property var modelData
      width: parent.width
      height: savedRow.implicitHeight + Style.space(24)
      radius: Style.cornerRadius
      color: Qt.alpha(Color.foreground, 0.035)
      Row {
        id: savedRow
        anchors.centerIn: parent
        width: parent.width - Style.space(24)
        spacing: Style.space(8)
        Column {
          width: parent.width - editButton.width - removeButton.width - parent.spacing * 2
          spacing: Style.space(4)
          Text {
            width: parent.width
            text: Model.controlLabel(device, editor.controls.filter(function(c) { return c.key === modelData.control })[0] || { key: modelData.control })
            textFormat: Text.PlainText
            elide: Text.ElideRight
            color: Color.foreground
            font.family: Style.font.family
            font.pixelSize: Style.font.body
          }
          Text {
            width: parent.width
            text: (modelData.app || "All apps") + " · " + Model.actionSummary(modelData)
            textFormat: Text.PlainText
            elide: Text.ElideRight
            color: editor.muted
            font.family: Style.font.family
            font.pixelSize: Style.font.caption
          }
        }
        Button { id: editButton; text: "Edit"; focusable: true; onClicked: editor.edit(modelData) }
        Button { id: removeButton; text: "Remove"; focusable: true; tooltipText: modelData.app ? "Remove this app override" : "Remove this action and its app overrides"; onClicked: service.deleteAction(modelData) }
      }
    }
  }
}
