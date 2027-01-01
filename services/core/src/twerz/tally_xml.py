"""TallyPrime XML v1, single loaded INR company with bill-wise sales and receipts."""

import http.client
import re
from collections import defaultdict
from datetime import date, datetime, timedelta
from io import BytesIO
from uuid import UUID
from xml.etree import ElementTree as ET

from twerz.daily import GUID, Report
from twerz.money import Paise, require
from twerz.tally_source import SourceBill

MAX_XML = 8 * 1024 * 1024
COMPANY = "GUID,BooksFrom,BaseCurrencyName"
VOUCHERS = (
    "GUID,AlterID,Date,VoucherTypeName,IsCancelled,IsOptional,PartyLedgerName,"
    "AllLedgerEntries.LedgerName,AllLedgerEntries.Amount,AllLedgerEntries.BillAllocations.Name,"
    "AllLedgerEntries.BillAllocations.BillType,AllLedgerEntries.BillAllocations.Amount,"
    "AllLedgerEntries.BillAllocations.BillCreditPeriod"
)


def request(day: date, start: date | None = None) -> bytes:
    # Only typed dates enter the template. No remote report names or TDL.
    kind, fields = ("Voucher", VOUCHERS) if start else ("Company", COMPANY)
    period = (
        f"<SVFROMDATE TYPE='Date'>{start:%Y%m%d}</SVFROMDATE><SVTODATE TYPE='Date'>{day:%Y%m%d}</SVTODATE>"
        if start
        else ""
    )
    extra = (
        (
            "<COMPUTE>TwerzCompany : $GUID:Company:##SVCurrentCompany</COMPUTE>"
            "<COMPUTE>TwerzLedger : $GUID:Ledger:$PartyLedgerName</COMPUTE>"
            "<COMPUTE>TwerzCurrency : $CurrencyName:Ledger:$PartyLedgerName</COMPUTE>"
        )
        if start
        else ""
    )
    return (
        f"<ENVELOPE><HEADER><VERSION>1</VERSION><TALLYREQUEST>Export</TALLYREQUEST>"
        f"<TYPE>Collection</TYPE><ID>Twerz{kind}V1</ID></HEADER><BODY><DESC><STATICVARIABLES>"
        f"<SVEXPORTFORMAT>$$SysName:XML</SVEXPORTFORMAT>{period}</STATICVARIABLES><TDL><TDLMESSAGE>"
        f'<COLLECTION NAME="Twerz{kind}V1"><TYPE>{kind}</TYPE><FETCH>{fields}</FETCH>{extra}'
        "</COLLECTION></TDLMESSAGE></TDL></DESC></BODY></ENVELOPE>"
    ).encode("ascii")


def read(port: int, body: bytes) -> bytes:
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=8)
    try:
        conn.request("POST", "/", body, {"Content-Type": "text/xml; charset=utf-8"})
        res = conn.getresponse()
        if res.status != 200 or res.getheader("Content-Encoding"):
            raise OSError("Export unavailable")
        data = res.read(MAX_XML + 1)
        require(len(data) <= MAX_XML, "Oversize export")
        return data
    finally:
        conn.close()


def one(el: ET.Element, name: str) -> str:
    items = el.findall(name)
    require(len(items) == 1 and len(items[0]) == 0, "Missing or duplicate field")
    value = (items[0].text or "").strip()
    require(0 < len(value) <= 128, "Invalid value")
    return value


def collection(data: bytes, kind: str) -> list[ET.Element]:
    require(len(data) <= MAX_XML, "Oversize export")
    raw = data.decode("utf-8-sig")
    require(
        "<!" not in raw
        and "\x00" not in raw
        and not re.search(r"encoding\s*=\s*['\"](?!utf-8['\"])", raw, re.IGNORECASE),
        "Invalid XML",
    )
    depth = 0
    root: ET.Element | None = None
    for nodes, (event, node) in enumerate(
        ET.iterparse(BytesIO(data), events=("start", "end")), 1
    ):
        if root is None:
            root = node
        depth += 1 if event == "start" else -1
        require(depth <= 12 and nodes <= 160000, "Invalid structure")
    if root is None or root.tag != "ENVELOPE" or root.find(".//LINEERROR") is not None:
        raise ValueError("Invalid envelope")
    require(
        len(root.findall("HEADER")) == 1
        and len(root.findall("BODY")) == 1
        and len(root.findall("BODY/DATA")) == 1
        and len(root.findall("HEADER/VERSION")) <= 1
        and all(n.text == "1" and not len(n) for n in root.findall("HEADER/VERSION")),
        "Unsupported envelope",
    )
    require(one(root, "HEADER/STATUS") == "1", "Export failed")
    sets = root.findall("BODY/DATA/COLLECTION")
    require(
        len(sets) == 1
        and len(sets[0]) > 0
        and all(item.tag == kind for item in sets[0]),
        "Unexpected collection",
    )
    return list(sets[0])


def calendar(value: str) -> date:
    require(bool(re.fullmatch("[0-9]{8}", value)), "Invalid date")
    return datetime.strptime(value, "%Y%m%d").date()


def company(port: int, day: date) -> tuple[str, date]:
    rows = collection(read(port, request(day)), "COMPANY")
    require(len(rows) == 1, "Load exactly one company")
    guid = one(rows[0], "GUID")
    require(
        bool(re.fullmatch(GUID, guid))
        and one(rows[0], "BASECURRENCYNAME") in ("INR", "Rs.", "\u20b9"),
        "Check company",
    )
    start = calendar(one(rows[0], "BOOKSFROM"))
    require(start <= day, "Check period")
    return guid, start


def amount(value: str, sale: bool) -> int:
    require(value.startswith("-") == sale, "Check debit or credit")
    return Paise.parse(value.removeprefix("-")).value


def money(value: int) -> str:
    return f"{value // 100}.{value % 100:02d}"


def parse(data: bytes, generation: UUID, guid: str, start: date, day: date) -> Report:
    sales: dict[tuple[str, str, int], SourceBill] = {}
    references: dict[tuple[str, str], list[tuple[str, str, int]]] = defaultdict(list)
    receipts: list[tuple[str, str, date, int]] = []
    cancelled_ids: dict[str, int] = {}
    applied: dict[tuple[str, str, int], int] = defaultdict(int)
    seen = set()
    mark = 0
    for v in collection(data, "VOUCHER"):
        require(one(v, "TWERZCOMPANY") == guid, "Company changed")
        voucher = one(v, "GUID")
        version = one(v, "ALTERID")
        require(
            bool(re.fullmatch(GUID, voucher) and re.fullmatch("[0-9]{1,19}", version)),
            "Invalid voucher identity",
        )
        alteration = int(version)
        require(voucher not in seen and alteration > 0, "Invalid voucher")
        seen.add(voucher)
        mark = max(mark, alteration)
        cancelled = one(v, "ISCANCELLED")
        require(
            cancelled in ("Yes", "No") and one(v, "ISOPTIONAL") == "No",
            "Review voucher",
        )
        issued = calendar(one(v, "DATE"))
        require(start <= issued <= day, "Check voucher date")
        if cancelled == "Yes":
            cancelled_ids[voucher] = alteration
            continue
        kind = one(v, "VOUCHERTYPENAME")
        require(kind in ("Sales", "Receipt"), "Unsupported voucher type")
        sale = kind == "Sales"
        party = one(v, "PARTYLEDGERNAME")
        ledger = one(v, "TWERZLEDGER")
        require(
            bool(re.fullmatch(GUID, ledger))
            and one(v, "TWERZCURRENCY") in ("INR", "Rs.", "\u20b9"),
            "Check ledger",
        )
        entries = v.findall("ALLLEDGERENTRIES.LIST") + v.findall("LEDGERENTRIES.LIST")
        party_entries = [e for e in entries if one(e, "LEDGERNAME") == party]
        require(len(party_entries) == 1, "Missing or split party")
        e = party_entries[0]
        allocations = e.findall("BILLALLOCATIONS.LIST")
        require(
            len(allocations) == 1 and len(v.findall(".//BILLALLOCATIONS.LIST")) == 1,
            "Review split or on-account entry",
        )
        a = allocations[0]
        ref = one(a, "NAME")
        value = amount(one(a, "AMOUNT"), sale)
        require(
            value > 0 and amount(one(e, "AMOUNT"), sale) == value, "Allocation mismatch"
        )
        if sale:
            key = ledger, ref, issued.year - int(issued.month < 4)
            references[ledger, ref].append(key)
            require(
                one(a, "BILLTYPE") == "New Ref" and key not in sales,
                "Ambiguous reference",
            )
            credit = one(a, "BILLCREDITPERIOD")
            match = re.fullmatch(r"([0-9]{1,4}) Days?", credit, re.IGNORECASE)
            require(match is not None, "Check credit period")
            due = issued + timedelta(days=int(credit.split()[0]))
            sales[key] = SourceBill(
                ledger=ledger,
                reference=ref,
                voucher=voucher,
                alteration=alteration,
                fy=issued.year - int(issued.month < 4),
                issued=issued.isoformat(),
                due=due.isoformat(),
                original=money(value),
                outstanding=money(value),
            )
        else:
            require(one(a, "BILLTYPE") == "Agst Ref", "Review receipt")
            receipts.append((ledger, ref, issued, value))
    for ledger, ref, paid, value in receipts:
        candidates = [
            k for k in references[ledger, ref] if sales[k].issued <= paid.isoformat()
        ]
        require(len(candidates) == 1, "Ambiguous or unmatched receipt")
        applied[candidates[0]] += value
    bills = []
    for key, bill in sorted(sales.items()):
        balance = Paise.parse(bill.original).value - applied.get(key, 0)
        require(balance >= 0, "Review excess allocation")
        bills.append(bill.model_copy(update={"outstanding": money(balance)}))
    report = Report(
        generation=generation,
        guid=guid,
        day=day,
        watermark=mark,
        bills=bills,
        cancellations=cancelled_ids,
        books_from=start,
    )
    report.validate_rows("Source")
    return report


def snapshot(port: int, day: date, generation: UUID, guid: str) -> Report:
    source, start = company(port, day)
    require(source == guid, "Wrong company")
    query = request(day, start)
    raw = read(port, query)
    require(
        raw == read(port, query) and (source, start) == company(port, day),
        "Unstable snapshot",
    )
    return parse(raw, generation, guid, start, day)
