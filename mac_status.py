"""Native macOS status item. Qt provides the shelf window and file operations."""
from __future__ import annotations

import objc
from AppKit import (
    NSApplication, NSApplicationActivationPolicyAccessory, NSEventMaskLeftMouseUp,
    NSEventMaskRightMouseUp, NSEventTypeRightMouseUp, NSImage, NSMenu, NSMenuItem,
    NSScreen, NSStatusBar, NSVariableStatusItemLength,
)
from Foundation import NSObject
from PySide6.QtCore import QRect


class _FileShelfStatusTarget(NSObject):
    @objc.IBAction
    def clicked_(self, sender):
        event = NSApplication.sharedApplication().currentEvent()
        if event is not None and event.type() == NSEventTypeRightMouseUp:
            self.owner.item.popUpStatusItemMenu_(self.owner.menu)
        else:
            self.owner.on_toggle()

    @objc.IBAction
    def chosen_(self, sender):
        self.owner.actions[sender.tag()]()


class MacStatusItem:
    """Use AppKit directly so macOS, not Qt, owns the top-level menu bar item."""

    def __init__(self):
        # With LSUIElement the application already has accessory activation policy.
        # Explicitly set it for source runs, too, and to keep the Dock uncluttered.
        NSApplication.sharedApplication().setActivationPolicy_(NSApplicationActivationPolicyAccessory)
        self.bar = NSStatusBar.systemStatusBar()
        self.item = self.bar.statusItemWithLength_(NSVariableStatusItemLength)
        self.button = self.item.button()
        if self.button is None:
            self.bar.removeStatusItem_(self.item)
            raise RuntimeError("AppKit did not create the FileShelf status button")
        self.target = _FileShelfStatusTarget.alloc().init()
        self.target.owner = self
        self.on_toggle = lambda: None
        self.actions = []
        self.menu = NSMenu.alloc().initWithTitle_("FileShelf")
        image = NSImage.imageWithSystemSymbolName_accessibilityDescription_(
            "tray.and.arrow.down", "FileShelf"
        )
        if image is not None:
            image.setTemplate_(True)
            self.button.setImage_(image)
        else:
            self.button.setTitle_("⇩")
        self.button.setToolTip_("FileShelf: drop files to keep or convert")
        self.button.setAccessibilityLabel_("FileShelf")
        self.button.setTarget_(self.target)
        self.button.setAction_("clicked:")
        self.button.sendActionOn_(NSEventMaskLeftMouseUp | NSEventMaskRightMouseUp)
        self.item.setVisible_(True)

    def configure(self, on_toggle, actions):
        self.on_toggle = on_toggle
        for title, callback in actions:
            if title is None:
                self.menu.addItem_(NSMenuItem.separatorItem())
                continue
            item = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(title, "chosen:", "")
            item.setTarget_(self.target)
            item.setTag_(len(self.actions))
            self.actions.append(callback)
            self.menu.addItem_(item)

    def geometry(self):
        window = self.button.window()
        screens = NSScreen.screens()
        if window is None or not screens:
            return QRect()
        # Cocoa uses bottom-left coordinates; Qt uses top-left coordinates.
        rect = window.convertRectToScreen_(self.button.convertRect_toView_(self.button.bounds(), None))
        top = screens[0].frame().origin.y + screens[0].frame().size.height
        return QRect(round(rect.origin.x), round(top - rect.origin.y - rect.size.height),
                     round(rect.size.width), round(rect.size.height))

    def is_visible(self):
        return bool(self.item.isVisible() and self.button.window() is not None
                    and self.geometry().isValid())

    def close(self):
        self.bar.removeStatusItem_(self.item)
        self.target.owner = None
