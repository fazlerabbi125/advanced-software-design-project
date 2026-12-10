| Decomposition | Services | Nanoentities | Dependencies | Cycles (SCC) | Entities | Relations | Responsibilities | Semantic | Granularity | Coupling | Cohesion |
|---|---|---|---|---|---|---|---|---|---|---|---|
| monolith_modules | 9 | 1.9 | 4.3 | 6.7 | 2.6 | 0.0 | 3.7 | 7.7 | 1.9 | 5.5 | 3.5 |
| baresi_schemaorg_L2 | 19 | 6.2 | 3.5 | 7.9 | 7.3 | 0.0 | 4.3 | 8.4 | 6.2 | 5.7 | 5.0 |
| baresi_gym_L2 | 10 | 0.6 | 3.5 | 7.0 | 1.5 | 0.0 | 3.7 | 7.7 | 0.6 | 5.2 | 3.2 |
| baresi_gym_L1 | 6 | 4.8 | 4.2 | 5.0 | 4.8 | 0.0 | 3.8 | 7.5 | 4.8 | 4.6 | 4.0 |
| final_six | 6 | 4.8 | 3.4 | 5.0 | 4.8 | 0.0 | 3.8 | 7.5 | 4.8 | 4.2 | 4.0 |
| final_six_designed | 6 | 6.5 | 0.9 | 10.0 | 6.5 | 0.0 | 3.8 | 7.5 | 6.5 | 5.5 | 4.5 |

- monolith_modules: cycles [['memberships', 'equipment', 'bookings', 'access']]; entities published on more than one relation ['Booking', 'PlanEntitlement', 'Membership', 'EquipmentUnit', 'Notification', 'User']
- baresi_schemaorg_L2: cycles [['Ticket', 'Reservation', 'GameServer', 'MediaObject', 'LocalBusiness']]; entities published on more than one relation ['ZoneOccupancy', 'EquipmentUnit', 'MembershipPlan', 'Notification', 'Membership', 'AccessLog', 'MemberProfile', 'PlanEntitlement', 'User', 'Booking', 'WaitlistEntry', 'TimetableSession', 'EquipmentFault']
- baresi_gym_L2: cycles [['Equipment', 'Reservation', 'Membership', 'Access']]; entities published on more than one relation ['User', 'PlanEntitlement', 'Membership', 'Booking', 'Notification', 'TimetableSession', 'ZoneOccupancy', 'EquipmentUnit']
- baresi_gym_L1: cycles [['Product', 'Visit', 'Place', 'Event']]; entities published on more than one relation ['PlanEntitlement', 'Membership', 'ZoneOccupancy', 'Notification', 'Booking', 'User']
- final_six: cycles [['membership', 'equipment', 'booking', 'access']]; entities published on more than one relation ['Booking', 'PlanEntitlement', 'Membership', 'Notification']
- final_six_designed: cycles none; entities published on more than one relation ['PlanEntitlement', 'Membership', 'Booking']
