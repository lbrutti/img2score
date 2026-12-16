// Import Scanned Score: reads a scanned PDF (or image) and opens it as a MuseScore score.
// The reading is done by engine/img2score.py, started here as a separate process.
// install.sh replaces @LAUNCHER@ with the path of that program.

import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import QtQuick.Dialogs as Dialogs
import MuseScore 3.0
import FileIO 3.0

MuseScore {
    title: "Import scanned score (PDF)"
    description: "Reads a scanned PDF or image of sheet music and opens it as an editable score"
    pluginType: "dialog"
    categoryCode: "composing-arranging-tools"
    thumbnailName: ""
    requiresScore: false
    version: "2.0"

    id: root
    width: 520
    height: 470

    readonly property string launcher: "@LAUNCHER@"
    readonly property string doubtColor: "#e0561b"
    property string inputPath: ""
    property string jobDir: ""
    property bool busy: false
    property string message: "Choose a scanned PDF to begin."
    property real progress: 0
    property var result: null

    SystemPalette { id: palette }

    QProcess { id: engine }
    FileIO { id: statusFile }

    function localPath(url) {
        return decodeURIComponent(url.toString().replace(/^file:\/\//, ""))
    }

    function startReading() {
        result = null
        progress = 0
        jobDir = statusFile.tempPath() + "/img2score-" + Date.now()
        statusFile.source = jobDir + "/status.json"
        var args = [inputPath, "--job", jobDir, "--lang", language.currentValue,
                    "--quality", quality.currentValue]
        if (pages.text.trim() !== "")
            args = args.concat(["--pages", pages.text.trim()])
        if (tab.checked)
            args.push("--tab")
        if (chords.checked)
            args.push("--chords")
        if (!marks.checked)
            args.push("--no-marks")
        busy = true
        message = "Starting…"
        engine.startWithArgs(launcher, args)
        poll.ticks = 0
        poll.start()
    }

    function readStatus() {
        if (!statusFile.exists())
            return null
        try {
            return JSON.parse(statusFile.read())
        } catch (e) {
            return null             // being written: the next tick reads it
        }
    }

    function finish(text) {
        poll.stop()
        busy = false
        message = text
    }

    Timer {
        id: poll
        property int ticks: 0
        interval: 700
        repeat: true
        onTriggered: {
            ticks++
            var s = root.readStatus()
            if (s === null) {
                if (ticks > 40)
                    root.finish("The reader did not start. Run install.sh again, then retry.")
                return
            }
            root.progress = s.progress
            root.message = s.message
            if (s.state === "error") {
                root.finish("Could not read this file: " + s.message)
            } else if (s.state === "done") {
                root.result = s
                root.finish(s.message)
                if (!root.readScore(s.score))
                    root.message = "The score was read but could not be opened. It is here: " + s.score
            }
        }
    }

    // Doubtful bars come with coloured notes; this gives every note its normal colour back.
    function clearMarks() {
        if (!curScore)
            return
        curScore.startCmd()
        var cursor = curScore.newCursor()
        for (var track = 0; track < curScore.ntracks; track++) {
            cursor.track = track
            cursor.rewind(0)
            while (cursor.segment) {
                var e = cursor.element
                if (e && e.type === Element.CHORD) {
                    for (var i = 0; i < e.notes.length; i++)
                        if (Qt.colorEqual(e.notes[i].color, doubtColor))
                            e.notes[i].color = "#000000"
                } else if (e && e.type === Element.REST && Qt.colorEqual(e.color, doubtColor)) {
                    e.color = "#000000"
                }
                cursor.next()
            }
        }
        curScore.endCmd()
    }

    Dialogs.FileDialog {
        id: picker
        title: "Choose a scanned score"
        nameFilters: ["Scanned scores (*.pdf *.png *.jpg *.jpeg *.tif *.tiff)"]
        onAccepted: {
            root.inputPath = root.localPath(selectedFile)
            root.message = "Ready to read."
        }
    }

    Rectangle {
        anchors.fill: parent
        color: palette.window
    }

    ColumnLayout {
        anchors.fill: parent
        anchors.margins: 20
        spacing: 12

        RowLayout {
            Layout.fillWidth: true
            Button {
                text: "Choose file…"
                enabled: !root.busy
                onClicked: picker.open()
            }
            Label {
                Layout.fillWidth: true
                elide: Text.ElideMiddle
                color: palette.windowText
                text: root.inputPath === "" ? "No file chosen" : root.inputPath.split("/").pop()
            }
        }

        GridLayout {
            columns: 2
            columnSpacing: 12
            rowSpacing: 8
            enabled: !root.busy

            Label { text: "Pages"; color: palette.windowText }
            TextField {
                id: pages
                Layout.preferredWidth: 240
                placeholderText: "All, or for example 1-3,5"
            }

            Label { text: "Text language"; color: palette.windowText }
            ComboBox {
                id: language
                Layout.preferredWidth: 240
                textRole: "label"
                valueRole: "code"
                model: [
                    { label: "English and Italian", code: "eng+ita" },
                    { label: "English", code: "eng" },
                    { label: "Italian", code: "ita" },
                    { label: "German", code: "deu" },
                    { label: "French", code: "fra" }
                ]
            }

            Label { text: "Reading"; color: palette.windowText }
            ComboBox {
                id: quality
                Layout.preferredWidth: 240
                textRole: "label"
                valueRole: "code"
                model: [
                    { label: "Most accurate (slower)", code: "best" },
                    { label: "Quick draft (notes only)", code: "fast" }
                ]
            }
        }

        CheckBox {
            id: tab
            enabled: !root.busy
            text: "The score has guitar tablature"
        }
        CheckBox {
            id: chords
            enabled: !root.busy
            text: "The score has chord names (C7, Dm…)"
        }
        CheckBox {
            id: marks
            enabled: !root.busy
            checked: true
            text: "Colour the bars that need checking"
        }

        ProgressBar {
            Layout.fillWidth: true
            visible: root.busy
            value: root.progress
        }
        Label {
            Layout.fillWidth: true
            Layout.fillHeight: true
            wrapMode: Text.Wrap
            verticalAlignment: Text.AlignTop
            color: palette.windowText
            text: root.message
        }

        RowLayout {
            Layout.fillWidth: true
            Button {
                text: "Remove colours"
                enabled: !root.busy && root.result !== null
                onClicked: root.clearMarks()
            }
            Item { Layout.fillWidth: true }
            Button {
                text: root.busy ? "Stop" : "Close"
                onClicked: {
                    if (root.busy) {
                        engine.terminate()
                        root.finish("Stopped.")
                    } else {
                        root.quit()
                    }
                }
            }
            Button {
                text: "Read score"
                highlighted: true
                enabled: !root.busy && root.inputPath !== ""
                onClicked: root.startReading()
            }
        }
    }
}
