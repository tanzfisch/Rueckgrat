import base64
import io
import json
import tarfile

from app.common import get_logger
logger = get_logger()


class CameraSettingsArchive:
    """#329 the surveillance export file: a .tar.gz with settings.json (the settings as GET /cameras/settings/export
    gave them before, version 2), people.json (the known people with their face features) and crops/<n>.jpg (the
    picture of each sample, CameraFaceCrop). an older export, the settings json alone (version 1), is read too"""

    VERSION = 2
    SETTINGS = "settings.json"
    PEOPLE = "people.json"
    CROPS = "crops"
    MAX_BYTES = 512 * 1024 * 1024      # unpacked, against a tar bomb

    @classmethod
    def pack(cls, settings: dict, people: list[dict], model: str) -> bytes:
        """people: ChatDB.export_camera_people"""
        crops: list[tuple[str, bytes]] = []
        exported = []
        for person in people:
            samples = []
            for sample in person["samples"]:
                entry = {"embedding": base64.b64encode(sample["embedding"]).decode("ascii")}
                if sample.get("crop"):
                    name = f"{cls.CROPS}/{len(crops) + 1}.jpg"
                    crops.append((name, sample["crop"]))
                    entry["crop"] = name
                samples.append(entry)
            exported.append({"name": person["name"], "group": person["group"], "samples": samples})
        settings = {**settings, "version": cls.VERSION}
        out = io.BytesIO()
        with tarfile.open(fileobj=out, mode="w:gz") as tar:
            cls._add(tar, cls.SETTINGS, json.dumps(settings, indent=2).encode("utf-8"))
            cls._add(tar, cls.PEOPLE, json.dumps({"version": cls.VERSION, "model": model, "people": exported},
                                                indent=2).encode("utf-8"))
            for name, crop in crops:
                cls._add(tar, name, crop)
        return out.getvalue()

    @staticmethod
    def _add(tar: tarfile.TarFile, name: str, data: bytes) -> None:
        info = tarfile.TarInfo(name)
        info.size = len(data)
        tar.addfile(info, io.BytesIO(data))

    @classmethod
    def is_archive(cls, raw: bytes) -> bool:
        return raw[:2] == b"\x1f\x8b"

    @classmethod
    def unpack(cls, raw: bytes) -> tuple[dict | None, dict | None, str | None]:
        """(settings, people, None) of an export file, people None for an older json export; (None, None, why) if it is
        not a surveillance export. people: {model, people: [{name, group, samples: [{embedding (bytes or None), crop
        (bytes or None)}]}]}"""
        if not cls.is_archive(raw):
            try:
                return json.loads(raw.decode("utf-8")), None, None
            except (ValueError, UnicodeDecodeError):
                return None, None, "not a surveillance settings file"
        try:
            files: dict[str, bytes] = {}
            total = 0
            with tarfile.open(fileobj=io.BytesIO(raw), mode="r:gz") as tar:
                for member in tar:
                    if not member.isfile():
                        continue
                    total += member.size
                    if total > cls.MAX_BYTES:
                        return None, None, "the file is too large"
                    files[member.name.lstrip("./")] = tar.extractfile(member).read()
        except (tarfile.TarError, OSError, EOFError):
            return None, None, "not a surveillance settings file"
        if cls.SETTINGS not in files:
            return None, None, "not a surveillance settings file"
        try:
            settings = json.loads(files[cls.SETTINGS].decode("utf-8"))
            people = json.loads(files[cls.PEOPLE].decode("utf-8")) if cls.PEOPLE in files else None
        except (ValueError, UnicodeDecodeError):
            return None, None, "not a surveillance settings file"
        if people is None:
            return settings, None, None
        problem = cls._people_problem(people)
        if problem is not None:
            return None, None, problem
        for person in people["people"]:
            for sample in person["samples"]:
                try:
                    embedding = base64.b64decode(sample.get("embedding") or "", validate=True)
                except ValueError:
                    return None, None, "a person's features are not valid"
                sample["embedding"] = embedding or None
                crop = sample.get("crop")
                sample["crop"] = files.get(crop) if isinstance(crop, str) else None
        return settings, people, None

    @staticmethod
    def _people_problem(people) -> str | None:
        if not isinstance(people, dict) or not isinstance(people.get("people"), list):
            return "people.json is not valid"
        for person in people["people"]:
            if not isinstance(person, dict) or not isinstance(person.get("name"), str) or not person["name"].strip():
                return "a known person without a name"
            if person.get("group") is not None and not isinstance(person["group"], str):
                return "a known person's group is not valid"
            samples = person.setdefault("samples", [])
            if not isinstance(samples, list) or not all(isinstance(s, dict) for s in samples):
                return "a known person's samples are not valid"
        if people.get("model") is not None and not isinstance(people.get("model"), str):
            return "the face model is not valid"
        return None
