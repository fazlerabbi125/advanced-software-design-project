"""Build MicroValid system models (Service Cutter output format) for each BFS Gym decomposition.

Every decomposition is a mapping operation -> service. From that, using the same per-operation
read/write table (taken from the code on main, ee40c49):
  - an entity belongs to the service whose operations write it most often;
  - a relation X -> Y (OUTGOING) exists when an operation in X reads or writes an entity owned by Y;
    its shared entities are those entities' fields;
  - each of the report's 20 use cases belongs to the service of its entry operation.
"""
import json, collections, sys

FIELDS = {  # nanoentities: non-key fields of app/models (plus Redis zone occupancy)
    "User": ["email", "passwordHash", "role", "isActive"],
    "RefreshToken": ["jti", "familyId", "expiresAt", "revokedAt"],
    "MemberProfile": ["name", "phone", "dateOfBirth", "biometricTemplateId", "biometricImageKey", "biometricUploadedAt"],
    "MembershipPlan": ["name", "isActive", "price", "currency", "durationDays", "bookingWindowDays", "weeklyBookingLimit"],
    "PlanEntitlement": ["entitlement"],
    "Membership": ["status", "startsOn", "endsOn", "paymentReference", "stripeSessionId", "renewedFrom"],
    "StripeEvent": ["stripeEventId"],
    "TimetableSession": ["resourceName", "resourceType", "startsAt", "endsAt", "capacity", "allocatedCount", "stationCount"],
    "Booking": ["resourceName", "resourceType", "startsAt", "endsAt", "status"],
    "WaitlistEntry": ["status", "offeredAt"],
    "EquipmentUnit": ["name", "equipmentType", "zone", "inService"],
    "EquipmentFault": ["description", "status", "reviewedAt", "resolvedAt"],
    "AccessLog": ["event", "zone", "occurredAt", "source", "staffReason"],
    "DeniedAccessAttempt": ["zone", "confidence", "reason", "occurredAt"],
    "ZoneOccupancy": ["zone", "currentCount", "vipQueue"],
    "Notification": ["eventType", "payload", "isRead", "readAt"],
}

# operation: (module tag, writes, reads)
OPS = {
    "register": ("auth", ["User"], []),
    "login": ("auth", ["RefreshToken"], ["User"]),
    "refresh": ("auth", ["RefreshToken"], ["User"]),
    "upload_biometric_image": ("members", ["MemberProfile"], ["User"]),
    "list_plans": ("memberships", [], ["MembershipPlan", "PlanEntitlement"]),
    "create_plan": ("memberships", ["MembershipPlan", "PlanEntitlement"], []),
    "list_all_plans": ("memberships", [], ["MembershipPlan", "PlanEntitlement"]),
    "update_plan": ("memberships", ["MembershipPlan", "PlanEntitlement"], []),
    "deactivate_plan": ("memberships", ["MembershipPlan"], []),
    "purchase_membership": ("memberships", ["Membership"], ["MembershipPlan", "User"]),
    "list_my_memberships": ("memberships", [], ["Membership", "MembershipPlan"]),
    "cancel_my_membership": ("memberships", ["Membership", "Notification"], []),
    "renew_my_membership": ("memberships", ["Membership"], ["MembershipPlan"]),
    "stream_notifications": ("notifications", [], ["Notification"]),
    "mark_notification_read": ("notifications", ["Notification"], []),
    "stripe_webhook": ("payments", ["StripeEvent", "Membership", "Notification"], []),
    "create_session": ("sessions", ["TimetableSession"], ["EquipmentUnit"]),
    "list_upcoming_sessions": ("sessions", [], ["TimetableSession"]),
    "generate_equipment_slots": ("sessions", ["TimetableSession"], ["EquipmentUnit"]),
    "create_booking": ("bookings", ["Booking", "TimetableSession", "WaitlistEntry", "Notification"], ["Membership", "MembershipPlan", "PlanEntitlement", "EquipmentUnit"]),
    "list_my_waitlist_entries": ("bookings", [], ["WaitlistEntry"]),
    "accept_waitlist_offer": ("bookings", ["WaitlistEntry", "Booking", "TimetableSession", "Notification"], []),
    "list_my_bookings": ("bookings", [], ["Booking"]),
    "check_in_to_booking": ("bookings", ["Booking", "AccessLog"], ["TimetableSession"]),
    "cancel_booking": ("bookings", ["Booking", "TimetableSession", "Notification"], ["WaitlistEntry"]),
    "check_in": ("access", ["AccessLog", "ZoneOccupancy", "DeniedAccessAttempt"], ["MemberProfile", "Membership", "PlanEntitlement", "Booking"]),
    "manual_check_in": ("access", ["AccessLog", "ZoneOccupancy"], ["MemberProfile", "Membership"]),
    "check_out": ("access", ["AccessLog", "ZoneOccupancy"], []),
    "current_occupancy": ("access", [], ["ZoneOccupancy"]),
    "device_check_in": ("access", ["AccessLog", "ZoneOccupancy", "DeniedAccessAttempt"], ["MemberProfile", "Membership", "PlanEntitlement"]),
    "my_waitlist_position": ("access", [], ["ZoneOccupancy"]),
    "leave_waitlist": ("access", ["ZoneOccupancy"], []),
    "list_units": ("equipment", [], ["EquipmentUnit"]),
    "register_unit": ("equipment", ["EquipmentUnit"], []),
    "report_fault": ("equipment", ["EquipmentFault"], ["EquipmentUnit"]),
    "list_faults": ("equipment", [], ["EquipmentFault"]),
    "confirm_fault": ("equipment", ["EquipmentFault", "EquipmentUnit", "Booking", "Notification"], []),
    "dismiss_fault": ("equipment", ["EquipmentFault"], []),
    "resolve_fault": ("equipment", ["EquipmentFault", "EquipmentUnit"], []),
}

USE_CASES = {  # report section 4 use cases -> entry operation
    "Register and log in": "register", "Enrol biometric profile": "upload_biometric_image",
    "Configure plans and entitlements": "create_plan", "Purchase membership": "purchase_membership",
    "Confirm payment (Stripe webhook)": "stripe_webhook", "Renew membership": "renew_my_membership",
    "Cancel membership": "cancel_my_membership", "Manage timetable and resources": "create_session",
    "View timetable and occupancy": "list_upcoming_sessions", "Book session": "create_booking",
    "Cancel booking": "cancel_booking", "Join waitlist": "list_my_waitlist_entries",
    "Offer and accept waitlist place": "accept_waitlist_offer", "Record no-shows and expire offers": "list_my_bookings",
    "Check in by biometric scan": "device_check_in", "Manual check-in": "manual_check_in",
    "Check out": "check_out", "Report equipment fault": "report_fault",
    "Review fault and reallocate bookings": "confirm_fault", "Read notifications": "stream_notifications",
}


def build(name, op_to_service):
    services = sorted(set(op_to_service.values()))
    writes = collections.defaultdict(collections.Counter)
    for op, svc in op_to_service.items():
        for e in OPS[op][1]:
            writes[e][svc] += 1
    owner = {}
    for e in FIELDS:
        if writes[e]:
            owner[e] = writes[e].most_common(1)[0][0]
        else:  # read-only entity: the service that reads it most
            r = collections.Counter(op_to_service[o] for o, v in OPS.items() if e in v[2])
            owner[e] = r.most_common(1)[0][0]
    deps = collections.defaultdict(set)
    for op, svc in op_to_service.items():
        for e in OPS[op][1] + OPS[op][2]:
            if owner[e] != svc:
                deps[(svc, owner[e])].add(e)
    model = {
        "name": name,
        "services": [{"name": s, "id": s, "nanoentities": [f"{e}.{f}" for e in FIELDS if owner[e] == s for f in FIELDS[e]]} for s in services],
        "relations": [{"serviceA": a, "serviceB": b, "direction": "OUTGOING",
                       "sharedEntities": [f"{e}.{f}" for e in sorted(es) for f in FIELDS[e]]} for (a, b), es in sorted(deps.items())],
        "useCaseResponsibility": {},
    }
    for uc, op in USE_CASES.items():
        model["useCaseResponsibility"].setdefault(op_to_service[op], []).append(uc)
    # services owning no entity still need an entry (MicroValid counts them)
    return model


def from_baresi(path):
    R = json.load(open(path))
    return {r["name"]: r["group"] for r in R}


FINAL = {"auth": "identity", "members": "identity", "memberships": "membership", "payments": "membership",
         "sessions": "booking", "bookings": "booking", "access": "access", "equipment": "equipment",
         "notifications": "notification"}

def final_six_designed():
    """The six services as designed: each owns its tables; cross-service writes become events; booking and
    access read local copies built from events. Relations are communication paths, publisher -> consumer for
    events and caller -> callee for calls (direction OUTGOING = serviceA depends on or sends to serviceB)."""
    own = {"identity": ["User", "RefreshToken", "MemberProfile"],
           "membership": ["MembershipPlan", "PlanEntitlement", "Membership", "StripeEvent"],
           "booking": ["TimetableSession", "Booking", "WaitlistEntry"],
           "access": ["AccessLog", "DeniedAccessAttempt", "ZoneOccupancy"],
           "equipment": ["EquipmentUnit", "EquipmentFault"],
           "notification": ["Notification"]}
    links = [  # (from, to, entities carried)
        # what each event really carries (no trimming to please the duplicate check)
        ("identity", "access", ["MemberProfile"]),                                   # BiometricEnrolled
        ("membership", "booking", ["Membership", "MembershipPlan", "PlanEntitlement"]),  # Membership* -> local copy with plan rules
        ("membership", "access", ["Membership", "PlanEntitlement"]),                 # Membership* -> local copy
        ("membership", "notification", ["Membership"]),                              # activated, renewed, cancelled, payment failed
        ("booking", "access", ["Booking"]),                                          # BookingConfirmed, used for booked-area check-in
        ("booking", "notification", ["Booking", "WaitlistEntry"]),                   # BookingConfirmed/Cancelled, WaitlistOffered
        ("equipment", "booking", ["EquipmentUnit", "EquipmentFault"]),               # UnitRegistered, FaultConfirmed
    ]
    model = {"name": "final_six_designed",
             "services": [{"name": s, "id": s, "nanoentities": [f"{e}.{f}" for e in es for f in FIELDS[e]]} for s, es in own.items()],
             "relations": [{"serviceA": a, "serviceB": b, "direction": "OUTGOING",
                            "sharedEntities": [f"{e}.{f}" for e in es for f in FIELDS[e]]} for a, b, es in links],
             "useCaseResponsibility": {}}
    for uc, op in USE_CASES.items():
        model["useCaseResponsibility"].setdefault(FINAL[OPS[op][0]], []).append(uc)
    return model


if __name__ == "__main__":
    json.dump(final_six_designed(), open("model_final_six_designed.json", "w"), indent=1)
    print("wrote model_final_six_designed.json 6 services")
    decomps = {
        "monolith_modules": {op: v[0] for op, v in OPS.items()},
        "baresi_schemaorg_L2": from_baresi("../results/r_schema_L2_t0.0.json"),
        "baresi_gym_L1": from_baresi("../results/r_gym_L1_t0.0.json"),
        "baresi_gym_L2": from_baresi("../results/r_gym_L2_t0.0.json"),
        "final_six": {op: FINAL[v[0]] for op, v in OPS.items()},
    }
    for name, m in decomps.items():
        missing = set(OPS) - set(m)
        assert not missing, (name, missing)
        json.dump(build(name, m), open(f"model_{name}.json", "w"), indent=1)
        print("wrote", f"model_{name}.json", len(set(m.values())), "services")
