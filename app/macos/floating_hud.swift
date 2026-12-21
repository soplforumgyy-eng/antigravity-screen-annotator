import Cocoa
import Foundation
import WebKit

// MARK: - 原生全屏透明画板（直接在当前网页/应用上落笔画箭头、红框、画笔、编号）

enum DrawTool: String {
    case arrow
    case pen
    case rect
    case circle
    case badge
}

struct DrawStroke {
    let tool: DrawTool
    let color: NSColor
    let lineWidth: CGFloat
    var start: NSPoint
    var end: NSPoint
    var points: [NSPoint] = []
    var badgeNumber: Int = 0
}

final class OverlayPanel: NSPanel {
    override var canBecomeKey: Bool { true }
    override var canBecomeMain: Bool { true }
}

final class OverlayToolbarView: NSVisualEffectView {
    override func resetCursorRects() {
        addCursorRect(bounds, cursor: .arrow)
    }

    override func mouseDown(with event: NSEvent) {
        // 拦截工具栏空白区域点击，避免透传到画板误画笔触
    }
}

final class PointerButton: NSButton {
    override func resetCursorRects() {
        addCursorRect(bounds, cursor: .pointingHand)
    }
}

final class ScreenDrawCanvasView: NSView {
    var tool: DrawTool = .arrow
    var strokeColor: NSColor = NSColor(red: 0.96, green: 0.26, blue: 0.26, alpha: 1.0)
    var lineWidth: CGFloat = 3.8

    var strokes: [DrawStroke] = []
    var currentStroke: DrawStroke?
    var onKeyAction: ((String) -> Void)?
    weak var toolbarView: NSView?

    override var acceptsFirstResponder: Bool { true }

    override func resetCursorRects() {
        addCursorRect(bounds, cursor: .crosshair)
        if let tb = toolbarView, !tb.isHidden {
            addCursorRect(tb.frame, cursor: .arrow)
        }
    }

    override func mouseDown(with event: NSEvent) {
        let pt = convert(event.locationInWindow, from: nil)
        if tool == .badge {
            let nextNum = (strokes.filter { $0.tool == .badge }.map { $0.badgeNumber }.max() ?? 0) + 1
            strokes.append(DrawStroke(tool: .badge, color: strokeColor, lineWidth: lineWidth, start: pt, end: pt, badgeNumber: nextNum))
            needsDisplay = true
            return
        }
        currentStroke = DrawStroke(tool: tool, color: strokeColor, lineWidth: lineWidth, start: pt, end: pt, points: [pt])
        needsDisplay = true
    }

    override func mouseDragged(with event: NSEvent) {
        guard var s = currentStroke else { return }
        let pt = convert(event.locationInWindow, from: nil)
        s.end = pt
        if s.tool == .pen {
            s.points.append(pt)
        }
        currentStroke = s
        needsDisplay = true
    }

    override func mouseUp(with event: NSEvent) {
        guard var s = currentStroke else { return }
        let pt = convert(event.locationInWindow, from: nil)
        s.end = pt
        if s.tool == .pen {
            s.points.append(pt)
        }
        strokes.append(s)
        currentStroke = nil
        needsDisplay = true
    }

    override func keyDown(with event: NSEvent) {
        let flags = event.modifierFlags.intersection(.deviceIndependentFlagsMask)
        if event.keyCode == 53 { // Esc
            onKeyAction?("cancel")
            return
        }
        if event.keyCode == 36 || event.keyCode == 76 { // Return / Enter
            onKeyAction?("capture_smart")
            return
        }
        if flags.contains(.command), event.charactersIgnoringModifiers?.lowercased() == "z" {
            undo()
            return
        }
        switch event.charactersIgnoringModifiers?.lowercased() {
        case "a": onKeyAction?("tool:arrow")
        case "p": onKeyAction?("tool:pen")
        case "r": onKeyAction?("tool:rect")
        case "o": onKeyAction?("tool:circle")
        case "m": onKeyAction?("tool:badge")
        default: super.keyDown(with: event)
        }
    }

    func undo() {
        if !strokes.isEmpty {
            strokes.removeLast()
            needsDisplay = true
        }
    }

    func clearAll() {
        strokes.removeAll()
        currentStroke = nil
        needsDisplay = true
    }

    /// 返回所有标注笔触在当前视图坐标（左下角原点）下的联合包围盒
    func annotationsBoundingBox() -> NSRect? {
        guard !strokes.isEmpty else { return nil }
        var minX = CGFloat.greatestFiniteMagnitude
        var minY = CGFloat.greatestFiniteMagnitude
        var maxX = -CGFloat.greatestFiniteMagnitude
        var maxY = -CGFloat.greatestFiniteMagnitude

        func include(_ p: NSPoint, pad: CGFloat = 20) {
            minX = min(minX, p.x - pad)
            minY = min(minY, p.y - pad)
            maxX = max(maxX, p.x + pad)
            maxY = max(maxY, p.y + pad)
        }

        for s in strokes {
            if s.tool == .pen {
                for p in s.points { include(p) }
            } else {
                include(s.start)
                include(s.end)
            }
        }
        guard minX < maxX, minY < maxY else { return nil }
        return NSRect(x: minX, y: minY, width: maxX - minX, height: maxY - minY)
    }

    override func draw(_ dirtyRect: NSRect) {
        // 极低不透明度填充以稳定捕获全屏鼠标事件，肉眼 100% 透明直接看到底层网页
        NSColor(white: 0.0, alpha: 0.004).setFill()
        dirtyRect.fill()

        guard let ctx = NSGraphicsContext.current?.cgContext else { return }
        ctx.setShouldAntialias(true)
        ctx.setAllowsAntialiasing(true)

        for s in strokes {
            drawStroke(s, in: ctx)
        }
        if let cur = currentStroke {
            drawStroke(cur, in: ctx)
        }
    }

    private func drawStroke(_ s: DrawStroke, in ctx: CGContext) {
        ctx.saveGState()
        // 柔和深色外投影，保证无论白底网页还是黑底代码都极其醒目
        ctx.setShadow(offset: CGSize(width: 0, height: -1), blur: 3, color: NSColor(white: 0, alpha: 0.45).cgColor)
        ctx.setStrokeColor(s.color.cgColor)
        ctx.setFillColor(s.color.cgColor)
        ctx.setLineWidth(s.lineWidth)
        ctx.setLineCap(.round)
        ctx.setLineJoin(.round)

        switch s.tool {
        case .pen:
            if s.points.count > 1 {
                ctx.beginPath()
                ctx.move(to: s.points[0])
                for p in s.points.dropFirst() {
                    ctx.addLine(to: p)
                }
                ctx.strokePath()
            } else if let p = s.points.first {
                ctx.fillEllipse(in: CGRect(x: p.x - s.lineWidth / 2, y: p.y - s.lineWidth / 2, width: s.lineWidth, height: s.lineWidth))
            }

        case .rect:
            let r = CGRect(
                x: min(s.start.x, s.end.x),
                y: min(s.start.y, s.end.y),
                width: abs(s.end.x - s.start.x),
                height: abs(s.end.y - s.start.y)
            )
            let path = CGPath(roundedRect: r, cornerWidth: 6, cornerHeight: 6, transform: nil)
            ctx.addPath(path)
            ctx.strokePath()

        case .circle:
            let r = CGRect(
                x: min(s.start.x, s.end.x),
                y: min(s.start.y, s.end.y),
                width: abs(s.end.x - s.start.x),
                height: abs(s.end.y - s.start.y)
            )
            ctx.strokeEllipse(in: r)

        case .arrow:
            let dx = s.end.x - s.start.x
            let dy = s.end.y - s.start.y
            let dist = hypot(dx, dy)
            if dist < 2 { break }
            let angle = atan2(dy, dx)
            let headLen: CGFloat = max(16, s.lineWidth * 4.2)
            let headAngle: CGFloat = .pi / 6.5

            // 线尾稍微退回箭头内部避免穿出尖端
            let lineEnd = CGPoint(
                x: s.end.x - cos(angle) * (headLen * 0.55),
                y: s.end.y - sin(angle) * (headLen * 0.55)
            )
            ctx.beginPath()
            ctx.move(to: s.start)
            ctx.addLine(to: lineEnd)
            ctx.strokePath()

            let p1 = CGPoint(
                x: s.end.x - headLen * cos(angle - headAngle),
                y: s.end.y - headLen * sin(angle - headAngle)
            )
            let p2 = CGPoint(
                x: s.end.x - headLen * cos(angle + headAngle),
                y: s.end.y - headLen * sin(angle + headAngle)
            )
            ctx.beginPath()
            ctx.move(to: s.end)
            ctx.addLine(to: p1)
            ctx.addLine(to: p2)
            ctx.closePath()
            ctx.fillPath()

        case .badge:
            let r: CGFloat = 14
            let circleRect = CGRect(x: s.start.x - r, y: s.start.y - r, width: r * 2, height: r * 2)
            ctx.fillEllipse(in: circleRect)
            ctx.setStrokeColor(NSColor.white.cgColor)
            ctx.setLineWidth(2)
            ctx.strokeEllipse(in: circleRect)

            let numStr = "\(s.badgeNumber)" as NSString
            let attrs: [NSAttributedString.Key: Any] = [
                .font: NSFont.systemFont(ofSize: 13, weight: .bold),
                .foregroundColor: NSColor.white
            ]
            let sz = numStr.size(withAttributes: attrs)
            numStr.draw(at: NSPoint(x: s.start.x - sz.width / 2, y: s.start.y - sz.height / 2 - 0.5), withAttributes: attrs)
        }
        ctx.restoreGState()
    }
}

// MARK: - 主小浮窗宿主

final class KeyableHUDPanel: NSPanel {
    override var canBecomeKey: Bool { true }
    override var canBecomeMain: Bool { false }
}

final class FloatingHUDApp: NSObject, NSApplicationDelegate, WKScriptMessageHandler, WKUIDelegate, WKNavigationDelegate {
    let serverURL: String
    var panel: KeyableHUDPanel!
    var blurView: NSVisualEffectView!
    var hudWebView: WKWebView!
    var statusItem: NSStatusItem!

    // 全屏透明画板覆盖层
    var overlayPanel: OverlayPanel?
    var drawCanvas: ScreenDrawCanvasView?
    var overlayToolbar: OverlayToolbarView?
    var overlayToolBtns: [DrawTool: NSButton] = [:]
    var overlayColorBtns: [(NSColor, NSButton)] = []

    var isCapturing = false
    lazy var localSession: URLSession = {
        let cfg = URLSessionConfiguration.ephemeral
        cfg.connectionProxyDictionary = [:]
        cfg.timeoutIntervalForRequest = 15
        return URLSession(configuration: cfg)
    }()

    let capsuleSize = NSSize(width: 210, height: 44)
    let expandedSize = NSSize(width: 272, height: 486)

    init(serverURL: String) {
        self.serverURL = serverURL.trimmingCharacters(in: CharacterSet(charactersIn: "/"))
        super.init()
    }

    func applicationDidFinishLaunching(_ notification: Notification) {
        NSApp.setActivationPolicy(.accessory)
        setupStatusBar()
        setupFloatingPanel()
        panel.orderFrontRegardless()
    }

    func setupStatusBar() {
        statusItem = NSStatusBar.system.statusItem(withLength: NSStatusItem.variableLength)
        if let btn = statusItem.button {
            btn.title = "✦"
            btn.toolTip = "Antigravity 小浮窗"
        }
        let menu = NSMenu()
        menu.addItem(withTitle: "显示小浮窗", action: #selector(showPanelAction), keyEquivalent: "")
        menu.addItem(withTitle: "隐藏小浮窗", action: #selector(hidePanelAction), keyEquivalent: "")
        menu.addItem(NSMenuItem.separator())
        menu.addItem(withTitle: "区域截图", action: #selector(captureRegionAction), keyEquivalent: "")
        menu.addItem(withTitle: "全屏截图", action: #selector(captureFullAction), keyEquivalent: "")
        menu.addItem(withTitle: "屏幕直接画箭头 / 圈画", action: #selector(openScreenDrawOverlayAction), keyEquivalent: "")
        menu.addItem(withTitle: "打开完整网页工作台", action: #selector(openBrowserWorkbenchAction), keyEquivalent: "")
        menu.addItem(NSMenuItem.separator())
        menu.addItem(withTitle: "退出", action: #selector(quitAction), keyEquivalent: "q")
        for item in menu.items {
            item.target = self
        }
        statusItem.menu = menu
    }

    func makeRoundedMaskImage(radius: CGFloat) -> NSImage {
        let edge = radius * 2 + 2
        let size = NSSize(width: edge, height: edge)
        let img = NSImage(size: size, flipped: false) { rect in
            NSColor.black.setFill()
            NSBezierPath(roundedRect: rect, xRadius: radius, yRadius: radius).fill()
            return true
        }
        img.capInsets = NSEdgeInsets(top: radius, left: radius, bottom: radius, right: radius)
        img.resizingMode = .stretch
        return img
    }

    func applyCornerMask(radius: CGFloat) {
        blurView.maskImage = makeRoundedMaskImage(radius: radius)
        blurView.layer?.cornerRadius = radius
        blurView.layer?.masksToBounds = true
        hudWebView.wantsLayer = true
        hudWebView.layer?.cornerRadius = radius
        hudWebView.layer?.masksToBounds = true
        panel.invalidateShadow()
    }

    func setupFloatingPanel() {
        let screen = NSScreen.main?.visibleFrame ?? NSRect(x: 0, y: 0, width: 1440, height: 900)
        let originX = screen.maxX - capsuleSize.width - 24
        let originY = screen.maxY - capsuleSize.height - 20

        let rect = NSRect(origin: NSPoint(x: originX, y: originY), size: capsuleSize)
        panel = KeyableHUDPanel(
            contentRect: rect,
            styleMask: [.borderless, .nonactivatingPanel],
            backing: .buffered,
            defer: false
        )
        panel.isOpaque = false
        panel.backgroundColor = .clear
        panel.hasShadow = true
        panel.level = .floating
        panel.hidesOnDeactivate = false
        panel.collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary, .stationary]

        blurView = NSVisualEffectView(frame: NSRect(origin: .zero, size: capsuleSize))
        blurView.autoresizingMask = [.width, .height]
        blurView.material = .hudWindow
        blurView.blendingMode = .behindWindow
        blurView.state = .active
        blurView.wantsLayer = true
        blurView.layer?.borderWidth = 1
        blurView.layer?.borderColor = NSColor(white: 1.0, alpha: 0.16).cgColor

        let cfg = WKWebViewConfiguration()
        cfg.userContentController.add(self, name: "hud")

        hudWebView = WKWebView(frame: blurView.bounds, configuration: cfg)
        hudWebView.autoresizingMask = [.width, .height]
        hudWebView.setValue(false, forKey: "drawsBackground")
        hudWebView.uiDelegate = self
        hudWebView.navigationDelegate = self
        blurView.addSubview(hudWebView)

        panel.contentView = blurView
        applyCornerMask(radius: 22)
        if let url = URL(string: "\(serverURL)/hud") {
            hudWebView.load(URLRequest(url: url))
        }
    }

    func resizeHUD(expanded: Bool) {
        let target = expanded ? expandedSize : capsuleSize
        let old = panel.frame
        let screen = NSScreen.main?.visibleFrame ?? NSRect(x: 0, y: 0, width: 1440, height: 900)

        var newX = old.maxX - target.width
        var newY = old.maxY - target.height
        if newX < screen.minX + 12 { newX = screen.minX + 12 }
        if newX + target.width > screen.maxX - 12 { newX = screen.maxX - target.width - 12 }
        if newY < screen.minY + 12 { newY = screen.minY + 12 }

        panel.setFrame(NSRect(x: newX, y: newY, width: target.width, height: target.height), display: true, animate: true)
        applyCornerMask(radius: expanded ? 16 : 22)
        if expanded {
            NSApp.activate(ignoringOtherApps: true)
            panel.makeKeyAndOrderFront(nil)
        }
    }

    // MARK: - 全屏透明画板实现

    @objc func openScreenDrawOverlayAction() {
        if isCapturing { return }
        closeScreenOverlay(restoreHUD: false)

        // 确定鼠标当前所在屏幕
        let mouseLoc = NSEvent.mouseLocation
        let targetScreen = NSScreen.screens.first(where: { NSMouseInRect(mouseLoc, $0.frame, false) }) ?? NSScreen.main ?? NSScreen.screens[0]
        let frame = targetScreen.frame

        // 先藏起小浮窗，避免挡住底层网页
        panel.orderOut(nil)

        let ov = OverlayPanel(
            contentRect: frame,
            styleMask: [.borderless],
            backing: .buffered,
            defer: false
        )
        ov.isOpaque = false
        ov.backgroundColor = .clear
        ov.hasShadow = false
        ov.level = .screenSaver
        ov.ignoresMouseEvents = false
        ov.collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary]

        let canvas = ScreenDrawCanvasView(frame: NSRect(origin: .zero, size: frame.size))
        canvas.autoresizingMask = [.width, .height]
        canvas.onKeyAction = { [weak self] act in
            guard let self = self else { return }
            if act == "cancel" {
                self.closeScreenOverlay(restoreHUD: true)
            } else if act == "capture_smart" {
                self.captureOverlayAndFinish(mode: "smart")
            } else if act.hasPrefix("tool:") {
                let raw = String(act.dropFirst(5))
                if let t = DrawTool(rawValue: raw) {
                    self.selectOverlayTool(t)
                }
            }
        }

        // 顶部高对比深色磨砂浮条（白底/黑底网页都清晰锐利）
        let barW: CGFloat = 588
        let barH: CGFloat = 42
        let barRect = NSRect(x: (frame.width - barW) / 2, y: frame.height - barH - 46, width: barW, height: barH)
        let bar = OverlayToolbarView(frame: barRect)
        bar.material = .hudWindow
        bar.blendingMode = .behindWindow
        bar.state = .active
        bar.wantsLayer = true
        bar.layer?.backgroundColor = NSColor(red: 0.08, green: 0.09, blue: 0.13, alpha: 0.88).cgColor
        bar.layer?.cornerRadius = 21
        bar.layer?.masksToBounds = true
        bar.layer?.borderWidth = 1
        bar.layer?.borderColor = NSColor(white: 1.0, alpha: 0.24).cgColor
        bar.maskImage = makeRoundedMaskImage(radius: 21)

        overlayToolBtns.removeAll()
        overlayColorBtns.removeAll()

        let tools: [(DrawTool, String, CGFloat)] = [
            (.arrow, "↗ 箭头", 60),
            (.pen, "✎ 画笔", 60),
            (.rect, "▭ 框", 48),
            (.circle, "◯ 圆", 48),
            (.badge, "① 标", 48),
        ]
        var x: CGFloat = 10
        for (t, title, w) in tools {
            let btn = makeOverlayBtn(title: title, frame: NSRect(x: x, y: 7, width: w, height: 28))
            btn.tag = tools.firstIndex(where: { $0.0 == t }) ?? 0
            btn.target = self
            btn.action = #selector(overlayToolBtnClicked(_:))
            bar.addSubview(btn)
            overlayToolBtns[t] = btn
            x += w + 3
        }

        x += 4
        let colors: [NSColor] = [
            NSColor(red: 0.96, green: 0.26, blue: 0.26, alpha: 1.0), // 红
            NSColor(red: 0.98, green: 0.57, blue: 0.14, alpha: 1.0), // 橙
            NSColor(red: 0.23, green: 0.55, blue: 0.98, alpha: 1.0), // 蓝
            NSColor(red: 0.12, green: 0.78, blue: 0.50, alpha: 1.0), // 绿
        ]
        for (idx, col) in colors.enumerated() {
            let cBtn = PointerButton(frame: NSRect(x: x, y: 12, width: 18, height: 18))
            cBtn.title = ""
            cBtn.isBordered = false
            cBtn.wantsLayer = true
            cBtn.layer?.cornerRadius = 9
            cBtn.layer?.backgroundColor = col.cgColor
            cBtn.layer?.borderWidth = idx == 0 ? 2 : 0
            cBtn.layer?.borderColor = NSColor.white.cgColor
            cBtn.tag = idx
            cBtn.target = self
            cBtn.action = #selector(overlayColorClicked(_:))
            bar.addSubview(cBtn)
            overlayColorBtns.append((col, cBtn))
            x += 22
        }

        x += 6
        let undoBtn = makeOverlayBtn(title: "↩", frame: NSRect(x: x, y: 7, width: 28, height: 28))
        undoBtn.toolTip = "撤销 (⌘Z)"
        undoBtn.target = self
        undoBtn.action = #selector(overlayUndoClicked)
        bar.addSubview(undoBtn)
        x += 31

        let clrBtn = makeOverlayBtn(title: "清空", frame: NSRect(x: x, y: 7, width: 40, height: 28))
        clrBtn.target = self
        clrBtn.action = #selector(overlayClearClicked)
        bar.addSubview(clrBtn)
        x += 45

        let doneBtn = makeOverlayBtn(
            title: "✓ 完成并提问",
            frame: NSRect(x: x, y: 7, width: 88, height: 28),
            bg: NSColor(red: 0.06, green: 0.73, blue: 0.51, alpha: 0.95)
        )
        doneBtn.toolTip = "截取标注区域（含上下文）并立即自动录音提问 (Enter)"
        doneBtn.target = self
        doneBtn.action = #selector(overlayDoneSmartClicked)
        bar.addSubview(doneBtn)
        x += 92

        let cancelBtn = makeOverlayBtn(title: "✕", frame: NSRect(x: x, y: 7, width: 26, height: 28))
        cancelBtn.toolTip = "退出标注 (Esc)"
        cancelBtn.target = self
        cancelBtn.action = #selector(overlayCancelClicked)
        bar.addSubview(cancelBtn)

        canvas.toolbarView = bar
        canvas.addSubview(bar)
        ov.contentView = canvas

        overlayPanel = ov
        drawCanvas = canvas
        overlayToolbar = bar

        selectOverlayTool(.arrow)
        NSApp.activate(ignoringOtherApps: true)
        ov.makeKeyAndOrderFront(nil)
        ov.makeFirstResponder(canvas)
        ov.invalidateCursorRects(for: canvas)
        ov.invalidateCursorRects(for: bar)
    }

    func makeOverlayBtn(title: String, frame: NSRect, bg: NSColor = NSColor(white: 1.0, alpha: 0.1)) -> NSButton {
        let btn = PointerButton(frame: frame)
        btn.isBordered = false
        btn.wantsLayer = true
        btn.layer?.cornerRadius = 8
        btn.layer?.backgroundColor = bg.cgColor
        btn.attributedTitle = NSAttributedString(string: title, attributes: [
            .foregroundColor: NSColor.white,
            .font: NSFont.systemFont(ofSize: 11.5, weight: .semibold)
        ])
        return btn
    }

    func selectOverlayTool(_ tool: DrawTool) {
        drawCanvas?.tool = tool
        for (t, btn) in overlayToolBtns {
            btn.layer?.backgroundColor = (t == tool)
                ? NSColor(red: 0.23, green: 0.51, blue: 0.96, alpha: 0.95).cgColor
                : NSColor(white: 1.0, alpha: 0.08).cgColor
        }
    }

    @objc func overlayToolBtnClicked(_ sender: NSButton) {
        let all: [DrawTool] = [.arrow, .pen, .rect, .circle, .badge]
        if sender.tag >= 0 && sender.tag < all.count {
            selectOverlayTool(all[sender.tag])
        }
    }

    @objc func overlayColorClicked(_ sender: NSButton) {
        guard sender.tag >= 0 && sender.tag < overlayColorBtns.count else { return }
        drawCanvas?.strokeColor = overlayColorBtns[sender.tag].0
        for (idx, item) in overlayColorBtns.enumerated() {
            item.1.layer?.borderWidth = (idx == sender.tag) ? 2 : 0
        }
    }

    @objc func overlayUndoClicked() { drawCanvas?.undo() }
    @objc func overlayClearClicked() { drawCanvas?.clearAll() }
    @objc func overlayCancelClicked() { closeScreenOverlay(restoreHUD: true) }
    @objc func overlayDoneSmartClicked() { captureOverlayAndFinish(mode: "smart") }

    func closeScreenOverlay(restoreHUD: Bool) {
        overlayPanel?.orderOut(nil)
        overlayPanel = nil
        drawCanvas = nil
        overlayToolbar = nil
        if restoreHUD {
            panel.orderFrontRegardless()
        }
    }

    /// 所见即所得：隐藏顶部小条，把当前网页 + 你刚画在屏幕上的透明画板箭头/框一并高清截下来！
    func captureOverlayAndFinish(mode: String) {
        guard let ov = overlayPanel, let canvas = drawCanvas else { return }
        if isCapturing { return }
        isCapturing = true

        // 1. 只隐藏顶部控制条，把屏幕上的红色箭头/画笔留在画面里！
        overlayToolbar?.isHidden = true

        // 2. 计算截图矩形（macOS screencapture -R 使用左上角原点坐标）
        let screenFrame = ov.frame
        let mainScreenMaxY = NSScreen.screens.first?.frame.maxY ?? screenFrame.maxY

        var captureRectStr: String? = nil
        if mode == "smart", let bbox = canvas.annotationsBoundingBox() {
            // 向外智能扩充 220pt 上下文边距，确保既看清箭头指向，又看清周边网页排版
            let padX: CGFloat = 220
            let padY: CGFloat = 180
            var localRect = bbox.insetBy(dx: -padX, dy: -padY)
            // 最小尺寸保障
            if localRect.width < 460 {
                let d = (460 - localRect.width) / 2
                localRect = localRect.insetBy(dx: -d, dy: 0)
            }
            if localRect.height < 320 {
                let d = (320 - localRect.height) / 2
                localRect = localRect.insetBy(dx: 0, dy: -d)
            }
            let bounds = NSRect(origin: .zero, size: screenFrame.size)
            localRect = localRect.intersection(bounds)

            if !localRect.isNull && localRect.width > 40 && localRect.height > 40 {
                let globalX = screenFrame.origin.x + localRect.origin.x
                let globalTopY = mainScreenMaxY - (screenFrame.origin.y + localRect.maxY)
                captureRectStr = "\(Int(globalX)),\(Int(globalTopY)),\(Int(localRect.width)),\(Int(localRect.height))"
            }
        }

        DispatchQueue.global(qos: .userInitiated).async {
            // 仅等待 40ms 让顶部工具条隐身重绘完成，大幅提速
            Thread.sleep(forTimeInterval: 0.04)

            let tmpFile = NSTemporaryDirectory() + "sa_overlay_\(UUID().uuidString).png"
            let proc = Process()
            proc.executableURL = URL(fileURLWithPath: "/usr/sbin/screencapture")
            var args = ["-x"]
            if let r = captureRectStr {
                args.append(contentsOf: ["-R", r])
            }
            args.append(tmpFile)
            proc.arguments = args

            do {
                try proc.run()
                proc.waitUntilExit()
            } catch {
                DispatchQueue.main.async {
                    self.closeScreenOverlay(restoreHUD: true)
                    self.notifyCaptureResult(ok: false, message: "截屏失败")
                }
                return
            }

            DispatchQueue.main.async {
                self.closeScreenOverlay(restoreHUD: false)
            }

            let fm = FileManager.default
            guard fm.fileExists(atPath: tmpFile),
                  let data = try? Data(contentsOf: URL(fileURLWithPath: tmpFile)),
                  !data.isEmpty else {
                self.notifyCaptureResult(ok: false, message: "未能截到画面，请检查屏幕录制权限")
                return
            }
            try? fm.removeItem(atPath: tmpFile)
            self.uploadCapturedPNG(data)
        }
    }

    // MARK: - WebKit 消息桥接

    func userContentController(_ userContentController: WKUserContentController, didReceive message: WKScriptMessage) {
        guard let body = message.body as? [String: Any],
              let action = body["action"] as? String else { return }

        switch action {
        case "drag":
            if let evt = NSApp.currentEvent {
                panel.performDrag(with: evt)
            }
        case "resize":
            let expanded = (body["expanded"] as? Bool) ?? false
            resizeHUD(expanded: expanded)
        case "capture":
            let mode = (body["mode"] as? String) ?? "region"
            performCapture(mode: mode)
        case "openAnnotator":
            openScreenDrawOverlayAction()
        case "showMenu":
            showNativeMoreMenu()
        case "hide":
            panel.orderOut(nil)
        case "copy":
            if let txt = body["text"] as? String {
                let pb = NSPasteboard.general
                pb.clearContents()
                pb.setString(txt, forType: .string)
            }
        default:
            break
        }
    }

    func webView(_ webView: WKWebView, decidePolicyFor navigationAction: WKNavigationAction, decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
        if webView === hudWebView, navigationAction.navigationType == .linkActivated, let url = navigationAction.request.url {
            NSWorkspace.shared.open(url)
            decisionHandler(.cancel)
            return
        }
        decisionHandler(.allow)
    }

    @objc func showPanelAction() { panel.orderFrontRegardless() }
    @objc func hidePanelAction() { panel.orderOut(nil) }
    @objc func quitAction() { NSApp.terminate(nil) }
    @objc func captureRegionAction() { performCapture(mode: "region") }
    @objc func captureFullAction() { performCapture(mode: "full") }
    @objc func triggerNewChatAction() {
        hudWebView.evaluateJavaScript("window.onNativeNewChat && window.onNativeNewChat();", completionHandler: nil)
    }

    func showNativeMoreMenu() {
        let menu = NSMenu()
        menu.addItem(withTitle: "全屏截图", action: #selector(captureFullAction), keyEquivalent: "")
        menu.addItem(withTitle: "屏幕直接画箭头 / 圈画", action: #selector(openScreenDrawOverlayAction), keyEquivalent: "")
        menu.addItem(withTitle: "清空开启新对话", action: #selector(triggerNewChatAction), keyEquivalent: "")
        menu.addItem(NSMenuItem.separator())
        menu.addItem(withTitle: "打开完整网页工作台", action: #selector(openBrowserWorkbenchAction), keyEquivalent: "")
        menu.addItem(withTitle: "藏到顶部菜单栏", action: #selector(hidePanelAction), keyEquivalent: "")
        for item in menu.items { item.target = self }
        if let contentView = panel.contentView {
            let pt = NSPoint(x: contentView.bounds.maxX - 24, y: 4)
            menu.popUp(positioning: nil, at: pt, in: contentView)
        }
    }

    @objc func openBrowserWorkbenchAction() {
        if let url = URL(string: serverURL) {
            NSWorkspace.shared.open(url)
        }
    }

    func notifyCaptureResult(ok: Bool, message: String) {
        DispatchQueue.main.async {
            self.panel.orderFrontRegardless()
            self.isCapturing = false
            if let data = try? JSONSerialization.data(withJSONObject: [message]),
               let arrStr = String(data: data, encoding: .utf8) {
                let js = "window.onNativeCaptureDone && window.onNativeCaptureDone(\(ok ? "true" : "false"), (\(arrStr))[0]);"
                self.hudWebView.evaluateJavaScript(js, completionHandler: nil)
            }
        }
    }

    func uploadCapturedPNG(_ data: Data) {
        guard let url = URL(string: "\(self.serverURL)/api/inbox"),
              let body = try? JSONSerialization.data(withJSONObject: [
                "data_url": "data:image/png;base64,\(data.base64EncodedString())",
                "source": "floating_hud"
              ]) else {
            self.notifyCaptureResult(ok: false, message: "图片编码失败")
            return
        }

        var req = URLRequest(url: url)
        req.httpMethod = "POST"
        req.setValue("application/json", forHTTPHeaderField: "Content-Type")
        req.httpBody = body
        req.timeoutInterval = 15

        self.localSession.dataTask(with: req) { _, resp, err in
            if let err = err {
                self.notifyCaptureResult(ok: false, message: err.localizedDescription)
            } else if let http = resp as? HTTPURLResponse, (200...299).contains(http.statusCode) {
                self.notifyCaptureResult(ok: true, message: "")
            } else {
                self.notifyCaptureResult(ok: false, message: "保存截图失败")
            }
        }.resume()
    }

    func performCapture(mode: String) {
        if isCapturing { return }
        isCapturing = true
        panel.orderOut(nil)

        DispatchQueue.global(qos: .userInitiated).async {
            Thread.sleep(forTimeInterval: 0.16)
            let tmpFile = NSTemporaryDirectory() + "sa_hud_\(UUID().uuidString).png"
            let proc = Process()
            proc.executableURL = URL(fileURLWithPath: "/usr/sbin/screencapture")
            var args = ["-x"]
            if mode == "region" { args.append("-i") }
            args.append(tmpFile)
            proc.arguments = args

            let errPipe = Pipe()
            proc.standardError = errPipe
            do {
                try proc.run()
                proc.waitUntilExit()
            } catch {
                self.notifyCaptureResult(ok: false, message: "截图启动失败")
                return
            }

            let fm = FileManager.default
            guard fm.fileExists(atPath: tmpFile),
                  let data = try? Data(contentsOf: URL(fileURLWithPath: tmpFile)),
                  !data.isEmpty else {
                let errStr = String(data: errPipe.fileHandleForReading.readDataToEndOfFile(), encoding: .utf8) ?? ""
                self.notifyCaptureResult(ok: false, message: errStr.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty ? "已取消截图" : "请检查屏幕录制权限")
                return
            }
            try? fm.removeItem(atPath: tmpFile)
            self.uploadCapturedPNG(data)
        }
    }
}

let args = CommandLine.arguments
let serverUrl = args.count >= 2 ? args[1] : "http://127.0.0.1:18765"

let app = NSApplication.shared
let delegate = FloatingHUDApp(serverURL: serverUrl)
app.delegate = delegate
app.run()
