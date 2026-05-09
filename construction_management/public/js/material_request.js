frappe.ui.form.on('Material Request', {
    validate: function(frm) {
        if (!frm.doc.custom_schedule) {
            return;
        }

        return frappe.call({
            method: 'frappe.client.get',
            args: {
                doctype: 'Material Schedule',
                name: frm.doc.custom_schedule
            },
            callback: function(r) {
                if (r.message && r.message.activities) {
                    validate_material_request(frm, r.message.activities);
                }
            }
        });
    },
    on_submit: function(frm) {
        // Server-side hooks update the schedule and create downstream documents atomically.
    },
});

function validate_material_request(frm, activities) {
    let taskSectionAmounts = {};

    // Loop through items child table and sum the custom_activity amounts
    frm.doc.items.forEach(item => {
        let key = `${item.custom_activity}-${item.custom_section}`;
        if (!taskSectionAmounts[key]) {
            taskSectionAmounts[key] = 0;
        }
        taskSectionAmounts[key] += item.amount;
    });

    // Validate the amounts against the response from the Material Schedule
    for (let key in taskSectionAmounts) {
        let activityData = activities.find(act => `${act.task}-${act.section}` === key);

        if (activityData) {
            if (taskSectionAmounts[key] > activityData.amount) {
                let excessAmount = taskSectionAmounts[key] - activityData.amount;
                frappe.msgprint(`The total amount for activity and section combination ${key} exceeds the allowed amount by ${excessAmount}.`);
                frappe.validated = false;
                return;
            }
        } else {
            frappe.msgprint(`No matching activity and section combination ${key} found in the Material Schedule.`);
            frappe.validated = false;
            return;
        }
    }
}

