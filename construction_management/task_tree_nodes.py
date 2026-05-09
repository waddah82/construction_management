# construction_management/construction_management/projects_custom/task_tree_nodes.py

import frappe
from frappe import _


def _has_field(doctype, fieldname):
    return frappe.get_meta(doctype).has_field(fieldname)


def _first_existing_field(doctype, fieldnames):
    for fieldname in fieldnames:
        if _has_field(doctype, fieldname):
            return fieldname
    return None


def _get_submitted_parent_docs(child_doctype, parent_doctype, parentfield, task_field, current_task_id):
    if not task_field:
        return []

    return frappe.db.sql(
        f"""
        SELECT DISTINCT child.parent AS value, child.parent AS title, 0 AS expandable
        FROM `tab{child_doctype}` child
        INNER JOIN `tab{parent_doctype}` parent_doc ON parent_doc.name = child.parent
        WHERE child.parenttype = %s
          AND child.parentfield = %s
          AND child.`{task_field}` = %s
          AND parent_doc.docstatus = 1
        ORDER BY child.parent
        """,
        (parent_doctype, parentfield, current_task_id),
        as_dict=True,
    )


@frappe.whitelist()
def get_custom_task_children(doctype, parent, task=None, project=None, is_root=False):
    """
    تجلب المهام الأبناء، بالإضافة إلى Timesheet, Expense Claim, و Material Request المرتبطة.
    """
    
    # تحديد المهمة الحالية (Task ID)
    current_task_id = task if task else parent

    # 1. جلب المهام الأبناء القياسية
    filters = [["docstatus", "<", "2"]]

    if current_task_id and current_task_id not in ("All Tasks", "None", None, 'null'):
        filters.append(["parent_task", "=", current_task_id])
    elif not is_root:
        filters.append(["parent_task", "=", parent])
    else:
        filters.append(['ifnull(`parent_task`, "")', "=", ""])
        
    if project:
        filters.append(["project", "=", project])

    tasks = frappe.get_list(
        doctype,
        fields=["name as value", "subject as title", "is_group as expandable"],
        filters=filters,
        order_by="name",
    )
    
    # 2. إضافة الوثائق المرتبطة إذا كانت العقدة الحالية هي Task
    if current_task_id and current_task_id not in ("All Tasks", "None", None, 'null'):
        
        # أ. جلب Timesheet (عبر Time Log Detail)
        time_logs = _get_submitted_parent_docs(
            "Timesheet Detail",
            "Timesheet",
            "time_logs",
            _first_existing_field("Timesheet Detail", ["task", "custom_task", "custom_activity"]),
            current_task_id,
        )
        for log in time_logs:
            log["doctype"] = "Timesheet"
            log["title"] = _("Timesheet") + " - " + log["title"]
            log["is_leaf"] = True
            tasks.append(log)

        # ب. جلب Expense Claim (عبر Expense Claim Detail)
        expense_claims = _get_submitted_parent_docs(
            "Expense Claim Detail",
            "Expense Claim",
            "expenses",
            _first_existing_field("Expense Claim Detail", ["task", "custom_task", "custom_activity"]),
            current_task_id,
        )
        for claim in expense_claims:
            claim["doctype"] = "Expense Claim"
            claim["title"] = _("Expense Claim") + " - " + claim["title"]
            claim["is_leaf"] = True
            tasks.append(claim)

        # ج. جلب Material Request عبر جدول الأصناف
        material_requests = _get_submitted_parent_docs(
            "Material Request Item",
            "Material Request",
            "items",
            _first_existing_field("Material Request Item", ["custom_activity", "task", "custom_task"]),
            current_task_id,
        )
        for req in material_requests:
            req["doctype"] = "Material Request"
            req["title"] = _("Material Request") + " - " + req["title"]
            req["is_leaf"] = True
            tasks.append(req)
            
    return tasks