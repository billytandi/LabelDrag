"""Data model for annotations.

Points are stored in *image* coordinates (pixels of the original image),
not widget/screen coordinates.  This keeps the saved LabelMe JSON portable.
"""

from dataclasses import dataclass, field
from typing import List, Optional


@dataclass
class Annotation:
    label: str
    points: List[List[float]]  # [[x, y], ...] in image coordinates
    shape_type: str = "polygon"
    group_id: Optional[int] = None
    description: str = ""
    flags: dict = field(default_factory=dict)
    mask: Optional[object] = None  # LabelMe mask (normally None)
    color: Optional[str] = None

    def to_labelme_shape(self) -> dict:
        """Export a single shape in LabelMe JSON format."""
        return {
            "label": self.label,
            "points": self.points,
            "group_id": self.group_id,
            "description": self.description,
            "shape_type": self.shape_type,
            "flags": self.flags,
            "mask": self.mask,
        }
