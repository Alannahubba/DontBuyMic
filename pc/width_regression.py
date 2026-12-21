
import tkinter as tk
import unittest
from unittest.mock import patch
from dontbuymic import App, declare_dpi_awareness
from test_output_mode import ModeTests

def drain(root):
    for _ in range(5):
        root.update_idletasks()
        root.update()

declare_dpi_awareness()
for tag,scale,initial,saved in [
    ("unmapped-start",1,False,None),
    ("already-mapped-Tk-default",1,True,None),
    ("narrow-saved-window",1,True,[200,530,150,100]),
    ("high-DPI-saved-400px",1.25,True,[400,521,268,256]),
    ("small-work-area",1,True,[200,530,900,400]),
]:
    case=ModeTests()
    with patch.object(App,'auto_start',lambda self:None):
        case.setUp()
        try:
            case._dispose(case.root)
            root=tk.Tk()
            if initial: root.update()
            case.addCleanup(case._dispose,root)
            room=(0,0,360,540) if tag=="small-work-area" else (0,0,1600,900)
            with patch('dontbuymic.ui_scale',return_value=scale), patch('dontbuymic.work_area',return_value=room),patch('settings.load',return_value={'mode':'pc_mic','device_name':'','main_geometry':saved}):
                app=App(root)
                drain(root)
                floor=min(round(420*scale),room[2]-24)
                assert root.winfo_width() >= floor,(tag,root.winfo_width(),floor)
                assert root.minsize()[0] >= floor,(tag,root.minsize(),floor)
                assert root.winfo_width() <= room[2]-24
                if tag!='small-work-area':
                    assert app.advanced_toggle.winfo_width() >= 90 and app.meter.winfo_width()>50
                root.geometry('200x520')
                drain(root)
                assert root.winfo_width() >= floor,(tag,'reconfigure',root.winfo_width(),floor)
                print(tag,root.winfo_width(),root.minsize()[0])
        finally:
            case.doCleanups()

