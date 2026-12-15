"""
A contact's json as the hub stores it: identity (the contacts table's columns) and profile (its json column).
everything that reaches the db goes through Contact (PATCH /contacts/{id}, the default character, the contact
generator), so only the fields the chat and the hub read are kept, unknown keys are dropped. that also drops the
companion switch of an exported character file (profile.companion_settings.companion): only
PUT /contacts/{id}/companion sets the companion (profile.companion, kept by ChatDB.update_contact).
a save sends the whole contact: the profile replaces the stored one, identity fields left out keep theirs
"""
import copy
from typing import Annotated, Dict, Iterable, List, Literal, Optional

from pydantic import BaseModel, BeforeValidator, ConfigDict, ValidationError

from app.common import (IMAGE_STYLE_OPTIONS, CHATTINESS_OPTIONS, QUIET_HOUR_OPTIONS, PHOTO_OPTIONS, REACH_WINDOW_OPTIONS,
                        SURVEILLANCE_EVENT_OPTIONS)

GENDERS = ("male", "female")     # the contacts table's CHECK
NO_CIRCUMSTANCE = "none"         # #253 the circumstance answer "nothing new applies", never a key


def circumstance_key(key) -> str:
    """#253 a circumstance's key as stored and offered: lowercase words joined by _, "" when there is none"""
    key = "_".join(str(key or "").lower().split())
    return "" if key == NO_CIRCUMSTANCE else key


def circumstance_map(value):
    """#253 the circumstances as given (generated or edited): the keys normalised, entries without a key or that are no
    Circumstance dropped (a generated one never fails the contact), None when none is left (then none is stored)"""
    if not isinstance(value, dict):
        return None
    circumstances = {}
    for key, entry in value.items():
        try:
            if circumstance_key(key):
                circumstances[circumstance_key(key)] = Circumstance.model_validate(entry)
        except ValidationError:
            continue
    return circumstances or None


def option(options: Iterable[str]):
    """one of the options, "" (a select the chat's profile page left empty) is unset"""
    return Annotated[Optional[Literal[tuple(options)]], BeforeValidator(lambda value: value or None)]


class Part(BaseModel):
    model_config = ConfigDict(extra="ignore")


class Identity(Part):
    name: str
    gender: option(GENDERS) = None
    role: Optional[str] = None
    personality: Optional[str] = None


class Appearance(Part):
    image_style: option(IMAGE_STYLE_OPTIONS) = None
    general: Optional[str] = None
    face: Optional[str] = None
    hair: Optional[str] = None
    skin: Optional[str] = None
    upper_body: Optional[str] = None
    body: Optional[str] = None


class Objectives(Part):
    primary: Optional[str] = None
    secondary: Optional[List[str]] = None


class InteractionStyle(Part):
    tone: Optional[str] = None
    engagement: Optional[str] = None
    quirks: Optional[List[str]] = None


class PictureAssistant(Part):
    """what the contact wears and does in its profile picture"""
    action: Optional[str] = None
    head: Optional[str] = None
    upper_body: Optional[str] = None
    body: Optional[str] = None


class PictureContext(Part):
    location: Optional[str] = None
    topic: Optional[str] = None
    assistant: Optional[PictureAssistant] = None


class LlmParameters(Part):
    temperature: Optional[float] = None
    preffered_context_size: Optional[int] = None


class ImageParameters(Part):
    seed: Optional[int] = None
    steps: Optional[int] = None
    cfg: Optional[float] = None
    model: Optional[str] = None


class TtsParameters(Part):
    voice_id: Optional[str] = None


class CompanionSettings(Part):
    """app.companion.settings.CompanionSettings reads them, unset is the default"""
    chattiness: option(CHATTINESS_OPTIONS) = None
    quiet_from: option(QUIET_HOUR_OPTIONS) = None
    quiet_until: option(QUIET_HOUR_OPTIONS) = None
    photos: option(PHOTO_OPTIONS) = None
    reach_window: option(REACH_WINDOW_OPTIONS) = None
    surveillance_events: option(SURVEILLANCE_EVENT_OPTIONS) = None      # #273 ChatDB.surveillance_companions


class Circumstance(Part):
    """#253 how the contact is in one circumstance (a place, a kind of talk). what it sets takes the place of the global
    sheet's, what it leaves out stays global. description: when it applies, the context update picks by it"""
    description: Optional[str] = None
    objectives: Optional[Objectives] = None     # only secondary counts, the primary objective is always the global one
    interaction_style: Optional[InteractionStyle] = None
    body_language: Optional[str] = None
    style: Optional[str] = None


class Profile(Part):
    background_hook: Optional[str] = None
    relationship: Optional[str] = None
    body_language: Optional[str] = None
    style: Optional[str] = None
    sfw: Optional[str] = None
    appearance: Optional[Appearance] = None
    objectives: Optional[Objectives] = None
    interaction_style: Optional[InteractionStyle] = None
    profile_picture_context: Optional[PictureContext] = None
    llm_parameters: Optional[LlmParameters] = None
    image_parameters: Optional[ImageParameters] = None
    tts_parameters: Optional[TtsParameters] = None
    companion_settings: Optional[CompanionSettings] = None
    circumstances: Annotated[Optional[Dict[str, Circumstance]], BeforeValidator(circumstance_map)] = None     # #253 key -> it

    @staticmethod
    def is_nsfw(profile: dict) -> bool:
        """the one rule for a stored or given profile: unrestricted only when its sfw says NSFW. a missing, empty or
        any other value is safe for work. whether the user may have it is the db's call (ChatDB.get_contact_by_id)"""
        return str((profile or {}).get("sfw") or "").strip().lower() == "nsfw"

    @classmethod
    def stored(cls, profile) -> "Profile":
        """#253 a profile as the db gives it (a dict), an empty one when it does not validate: the circumstances are an
        extra, a turn never fails for them"""
        try:
            return cls.model_validate(profile or {})
        except ValidationError:
            return cls()

    def get_circumstance_options(self) -> Dict[str, str]:
        return {key: entry.description or key.replace("_", " ") for key, entry in (self.circumstances or {}).items()}

    def next_circumstance(self, picked, current) -> Optional[str]:
        """#253 sticky: the picked circumstance when it is one of the contact's, else the current one while it still is
        one (an empty, "none" or unknown answer keeps it), None when neither is"""
        for key in (circumstance_key(picked), circumstance_key(current)):
            if key in (self.circumstances or {}):
                return key
        return None

    @classmethod
    def with_circumstance(cls, profile: dict, key) -> Optional[dict]:
        """#253 a deep copy of the stored profile with the circumstance applied: its secondary objectives replace the
        global ones, its interaction style is merged field by field, its body language and style replace the global ones
        where it sets them, everything else stays global. None when the profile has no such circumstance"""
        entry = (cls.stored(profile).circumstances or {}).get(circumstance_key(key))
        if entry is None:
            return None
        merged = copy.deepcopy(profile)
        secondary = entry.objectives.secondary if entry.objectives else None
        if secondary:
            merged["objectives"] = {**(merged.get("objectives") or {}), "secondary": list(secondary)}
        style = {name: value for name, value in (entry.interaction_style.model_dump() if entry.interaction_style else {}).items() if value}
        if style:
            merged["interaction_style"] = {**(merged.get("interaction_style") or {}), **style}
        for name in ("body_language", "style"):
            if getattr(entry, name):
                merged[name] = getattr(entry, name)
        return merged


class Contact(Part):
    identity: Identity
    profile: Profile

    def columns(self) -> dict:
        """the identity fields given, as the contacts table's columns"""
        return self.identity.model_dump(exclude_none=True)

    def allow_nsfw(self, allowed: bool) -> "Contact":
        """a user without NSFW access cannot store an NSFW (or unset) contact: its sfw becomes "SFW". returns itself"""
        if not allowed:
            self.profile.sfw = "SFW"
        return self

    def profile_json(self) -> dict:
        """the profile as stored, unset fields left out"""
        return self.profile.model_dump(exclude_none=True)

    def resolve_voice(self, resolve) -> None:
        """the voice_id through resolve (a voices.json id or hash to the user's uuid), when there is one"""
        tts = self.profile.tts_parameters
        if tts is not None and tts.voice_id is not None:
            tts.voice_id = resolve(tts.voice_id)
