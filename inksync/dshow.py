"""Enumerate cameras in the same DirectShow category used by OpenCV."""

from ctypes import POINTER, c_ulong, c_void_p, c_wchar_p

from comtypes import COMMETHOD, GUID, HRESULT, IUnknown
from comtypes.automation import VARIANT
from comtypes.client import CreateObject


class PropertyBag(IUnknown):
    _iid_ = GUID("{55272A00-42CB-11CE-8135-00AA004BB851}")
    _methods_ = [COMMETHOD([], HRESULT, "Read", (["in"], c_wchar_p, "name"),
                            (["in", "out"], POINTER(VARIANT), "value"),
                            (["in"], c_void_p, "error_log"))]


class Moniker(IUnknown):
    _iid_ = GUID("{0000000F-0000-0000-C000-000000000046}")
    # Only BindToStorage is used. The previous slots are inherited from
    # IPersist and IPersistStream, followed by IMoniker::BindToObject.
    _methods_ = [COMMETHOD([], HRESULT, name) for name in
                 ("GetClassID", "IsDirty", "Load", "Save", "GetSizeMax", "BindToObject")] + [
        COMMETHOD([], HRESULT, "BindToStorage", (["in"], c_void_p, "context"),
                  (["in"], c_void_p, "left"), (["in"], POINTER(GUID), "interface_id"),
                  (["out"], POINTER(POINTER(PropertyBag)), "storage"))
    ]


class EnumMoniker(IUnknown):
    _iid_ = GUID("{00000102-0000-0000-C000-000000000046}")
    _methods_ = [COMMETHOD([], HRESULT, "Next", (["in"], c_ulong, "count"),
                            (["out"], POINTER(POINTER(Moniker)), "moniker"),
                            (["out"], POINTER(c_ulong), "returned"))]


class DeviceEnum(IUnknown):
    _iid_ = GUID("{29840822-5B84-11D0-BD3B-00A0C911CE86}")
    _methods_ = [COMMETHOD([], HRESULT, "CreateClassEnumerator",
                            (["in"], POINTER(GUID), "category"),
                            (["out"], POINTER(POINTER(EnumMoniker)), "enumerator"),
                            (["in"], c_ulong, "flags"))]


def camera_names():
    system = CreateObject(GUID("{62BE5D10-60EB-11D0-BD3B-00A0C911CE86}"), interface=DeviceEnum)
    cameras = GUID("{860BB310-5D01-11D0-BD3B-00A0C911CE86}")
    enumerator = system.CreateClassEnumerator(cameras, 0)
    names = []
    if enumerator:
        while True:
            item, count = enumerator.Next(1)
            if not count:
                break
            try:
                bag = item.BindToStorage(None, None, PropertyBag._iid_)
                name = bag.Read("FriendlyName", VARIANT(), None)
                names.append(str(getattr(name, "value", name)))
            except (OSError, AttributeError, TypeError, ValueError):
                names.append("")
    return names
