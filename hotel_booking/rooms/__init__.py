"""Rooms: which rooms the hotel sells, and which are in service. Public contract: Room, RoomCatalog and
FrontDesk."""
from hotel_booking.rooms.catalog import FrontDesk, Room, RoomCatalog

__all__ = ["FrontDesk", "Room", "RoomCatalog"]
