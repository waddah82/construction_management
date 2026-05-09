import frappe
from frappe import _
from frappe.utils import flt, nowdate


def _as_material_request_doc(doc):
    if isinstance(doc, str):
        return frappe.get_doc("Material Request", doc)

    if isinstance(doc, dict):
        if doc.get("doctype") == "Material Request":
            return frappe.get_doc(doc)
        if doc.get("name"):
            return frappe.get_doc("Material Request", doc.get("name"))

    return doc


def _get(row, fieldname, default=None):
    if hasattr(row, "get"):
        return row.get(fieldname, default)
    return getattr(row, fieldname, default)


def _get_task_section_amounts(doc):
    amounts = {}

    for item in _get(doc, "items", []) or []:
        amount = flt(_get(item, "amount"))
        if not amount:
            continue

        activity = _get(item, "custom_activity")
        section = _get(item, "custom_section")
        if not (activity and section):
            frappe.throw(
                _(
                    "Material Request Item {0} must have Activity and Section when a Material Schedule is selected."
                ).format(_get(item, "item_code") or _get(item, "idx"))
            )

        key = (activity, section)
        amounts[key] = flt(amounts.get(key)) + amount

    return amounts


def _get_material_schedule(doc):
    schedule_name = _get(doc, "custom_schedule")
    if not schedule_name:
        return None

    schedule = frappe.get_doc("Material Schedule", schedule_name)
    if not (_get(schedule, "activities", []) or []):
        frappe.throw(_("No activities found in Material Schedule {0}.").format(schedule_name))

    return schedule


def validate_material_schedule_amounts(doc, method=None):
    doc = _as_material_request_doc(doc)
    schedule = _get_material_schedule(doc)
    if not schedule:
        return

    available = {
        (_get(activity, "task"), _get(activity, "section")): flt(_get(activity, "amount"))
        for activity in _get(schedule, "activities", []) or []
    }

    for key, requested_amount in _get_task_section_amounts(doc).items():
        if key not in available:
            frappe.throw(
                _(
                    "No matching activity and section combination {0}-{1} found in Material Schedule {2}."
                ).format(key[0], key[1], schedule.name)
            )

        if requested_amount > available[key]:
            frappe.throw(
                _(
                    "The total amount for activity and section combination {0}-{1} exceeds the available amount by {2}."
                ).format(key[0], key[1], flt(requested_amount - available[key]))
            )


def _update_material_schedule_amounts(doc, multiplier):
    schedule = _get_material_schedule(doc)
    if not schedule:
        return

    amounts = _get_task_section_amounts(doc)
    for activity in _get(schedule, "activities", []) or []:
        key = (_get(activity, "task"), _get(activity, "section"))
        if key in amounts:
            activity.amount = flt(_get(activity, "amount")) + (multiplier * amounts[key])

    schedule.save(ignore_permissions=True)
    frappe.logger().debug("Material Schedule %s updated from Material Request %s", schedule.name, doc.name)


def update_material_schedule_on_cancel(doc, method=None):
    doc = _as_material_request_doc(doc)
    _update_material_schedule_amounts(doc, 1)


def on_submit_material_request(doc, method=None):
    doc = _as_material_request_doc(doc)
    _update_material_schedule_amounts(doc, -1)
    create_purchase_orders_and_expense_claims(doc=doc)


@frappe.whitelist()
def create_purchase_orders_and_expense_claims(material_request_name=None, doc=None):
    doc = _as_material_request_doc(doc or material_request_name)

    create_purchase_orders(doc)
    create_expense_claims(doc)

    return {"status": "success"}


@frappe.whitelist()
def create_purchase_orders(doc):
    doc = _as_material_request_doc(doc)

    for item in _get(doc, "items", []) or []:
        if _get(item, "custom_pay_priority") == "Pay Now" and _get(item, "custom_supplier_employee") == "Supplier":
            if not _get(item, "custom_party"):
                frappe.throw(_("Supplier is required for Pay Now item {0}.").format(_get(item, "item_code")))

            po = frappe.new_doc("Purchase Order")
            po.supplier = _get(item, "custom_party")
            po.company = _get(doc, "company")
            po.custom_material_request_id = doc.name
            po.transaction_date = _get(doc, "transaction_date") or nowdate()
            po.schedule_date = _get(doc, "schedule_date") or _get(item, "schedule_date")

            po.append(
                "items",
                {
                    "item_code": _get(item, "item_code"),
                    "schedule_date": _get(item, "schedule_date") or _get(doc, "schedule_date"),
                    "qty": flt(_get(item, "qty")),
                    "uom": _get(item, "uom"),
                    "rate": flt(_get(item, "rate")),
                    "material_request": doc.name,
                },
            )

            po.insert(ignore_permissions=True)
            po.submit()


@frappe.whitelist()
def create_expense_claims(doc):
    doc = _as_material_request_doc(doc)

    employees = {
        _get(item, "custom_party")
        for item in _get(doc, "items", []) or []
        if _get(item, "custom_pay_priority") == "Pay Now"
        and _get(item, "custom_supplier_employee") == "Employee"
        and _get(item, "custom_party")
    }

    for employee in employees:
        create_expense_claim(doc, employee)


def _get_expense_approver(employee):
    department = frappe.db.get_value("Employee", employee, "department")
    if not department:
        return None

    approver = frappe.get_doc("Department", department)
    return approver.expense_approvers[0].approver if approver.expense_approvers else None


def _get_payable_account(doc):
    company = _get(doc, "company")

    if company and frappe.get_meta("Company").has_field("default_payable_account"):
        payable_account = frappe.db.get_value("Company", company, "default_payable_account")
        if payable_account:
            return payable_account

    legacy_account = "2110 - Creditors - RIL "
    if frappe.db.exists("Account", legacy_account):
        return legacy_account

    frappe.throw(_("Default payable account is not configured for company {0}.").format(company))


def _get_expense_type(item):
    item_code = _get(item, "item_code")
    item_name = _get(item, "item_name")

    for value in (item_code, item_name):
        if value and frappe.db.exists("Expense Claim Type", value):
            return value

    frappe.throw(
        _("Expense Claim Type is required for item {0}. Create a matching Expense Claim Type or update the mapping.").format(
            item_code
        )
    )


@frappe.whitelist()
def create_expense_claim(doc, employee):
    doc = _as_material_request_doc(doc)

    expense_claim = frappe.new_doc("Expense Claim")
    expense_claim.employee = employee
    expense_claim.expense_approver = _get_expense_approver(employee)
    expense_claim.company = _get(doc, "company")
    expense_claim.custom_material_request_id = doc.name
    expense_claim.project = _get(doc, "custom_project_name")
    expense_claim.posting_date = _get(doc, "schedule_date") or nowdate()
    expense_claim.payable_account = _get_payable_account(doc)

    for item in _get(doc, "items", []) or []:
        if (
            _get(item, "custom_party") == employee
            and _get(item, "custom_pay_priority") == "Pay Now"
            and _get(item, "custom_supplier_employee") == "Employee"
        ):
            amount = flt(_get(item, "qty")) * flt(_get(item, "rate"))
            expense_claim.append(
                "expenses",
                {
                    "expense_type": _get_expense_type(item),
                    "amount": amount,
                    "sanctioned_amount": amount,
                    "cost_center": _get(item, "cost_center"),
                    "project": _get(doc, "custom_project_name"),
                    "description": _get(item, "custom_activity_name") or _get(item, "description"),
                },
            )

    if expense_claim.expenses:
        expense_claim.insert(ignore_permissions=True)
