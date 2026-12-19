"""Version 2 permit checklists: common industry practice, pending client approval."""


def _checks(*questions):
    # A leading "!" marks a control that must be in place: only Yes is accepted.
    return [{"id": str(index), "question": text.lstrip("!"), "mandatory": text.startswith("!"), "required": True}
            for index, text in enumerate(questions, start=1)]


def _field(key, label, kind="text", required=True):
    return {"id": key, "label": label, "kind": kind, "required": required}


def _template(scope, checks, fields=(), supervisor="Name of Competent Supervisor"):
    return {"checks": _checks(*checks),
            "field_schema": {"scope": scope, "supervisor_label": supervisor, "fields": list(fields)}}


BRIEFING = "!Has the work crew been briefed on the hazards, controls and emergency arrangements?"
PPE = "!Is the job-specific PPE available, in good condition and worn by every worker?"

CHECKLISTS = {
    "COLD_WORK": _template(
        "Manual Material Handling, Rebar works, Shuttering, Block works, Plastering & Concreting, Painting", [
            BRIEFING, PPE,
            "!Is the work area clean, level and free of slip, trip and fall hazards?",
            "Is the work area barricaded with safety signage displayed?",
            "!Is the lighting and ventilation sufficient for the work?",
            "!Are hand tools and power tools inspected, guarded and tagged?",
            "Are portable electrical tools connected through a 30 mA RCD / ELCB?",
            "Are protruding rebars fitted with rebar caps?",
            "Are shuttering and supports checked by a competent person?",
            "Are manual handling loads assessed, with team lifting or mechanical aids arranged?",
            "Are Safety Data Sheets available for paints, solvents and chemicals in use?",
            "Are materials stacked safely, clear of access routes and edges?",
        ]),
    "WORK_AT_HEIGHT": _template(
        "Scaffolding, Ladder works, Roof works, Edge works, Mobile elevated work platforms", [
            BRIEFING, PPE,
            "!Is barricading provided beyond 1 m from the edge?",
            "!Is there sufficient lighting in the work area?",
            "!Is there a safe means of access and egress?",
            "!Are equipment and tools inspected and tagged?",
            "Are rebar caps provided on protruding rebars below the work area?",
            "Are multiple personnel assigned and briefed for material handling?",
            "!Is safety signage displayed at the work area and below it?",
            "!Are full body harnesses with double lanyards inspected and anchored to a suitable point?",
            "Is the scaffold inspected and tagged safe for use by a competent person?",
            "Are tools tethered and toe boards or nets provided to stop falling objects?",
            "Are floor openings and fragile surfaces covered or guarded?",
            "!Is a rescue plan in place with the equipment and trained people available?",
            "Are weather and wind conditions suitable for the work?",
        ], [_field("access_equipment", "Access and fall protection equipment"),
            _field("rescue_plan", "Rescue plan reference", required=False)]),
    "HOT_WORK": _template(
        "Welding, Gas cutting, Grinding, Brazing, Soldering, Thermal spraying", [
            BRIEFING, PPE,
            "!Are combustible materials removed or protected within 11 m of the work?",
            "!Are suitable, inspected fire extinguishers available at the work location?",
            "!Is a trained fire watch assigned during the work and for at least 60 minutes after it?",
            "!Are fire blankets or screens in place to contain sparks and spatter?",
            "Are drains, ducts, floor and wall openings covered?",
            "Has a gas test confirmed the atmosphere is free of flammable gas or vapour?",
            "Are gas cylinders upright, secured and fitted with flashback arrestors?",
            "Are hoses, regulators, cables and holders inspected and free of damage?",
            "Is the welding machine earthed, with the return lead connected close to the work?",
            "!Is ventilation or fume extraction adequate?",
            "Are tanks, pipes or vessels emptied, cleaned and isolated before hot work?",
            "Are fire detection systems that were isolated recorded for reinstatement?",
        ], [_field("fire_watch", "Name of fire watch"), _field("fire_controls", "Fire extinguisher type and location")]),
    "LIFTING": _template(
        "Crane lifting, Hoisting, Forklift lifting, Rigging, Material shifting", [
            BRIEFING, PPE,
            "!Is the weight of the load known and within the SWL of the equipment and accessories?",
            "!Do the lifting equipment and accessories have valid third-party inspection certificates (within 6 months)?",
            "!Is the pre-use inspection complete, with the current monthly colour code on lifting accessories?",
            "!Is the anti-two-block limit switch working?",
            "!Is the slinging and de-slinging arrangement safe, with access provided?",
            "!Is the load swing area barricaded with warning signs displayed?",
            "!Are the operator, rigger and signaller competent and authorised?",
            "Is the ground firm and level, with outriggers fully extended on pads?",
            "Is a safe distance kept from overhead power lines?",
            "Are tag lines provided to control the load?",
            "Are wind and visibility conditions within the equipment limits?",
            "Is an approved lift plan available for critical or tandem lifts?",
        ], [_field("swl", "SWL of lifting accessories (Ton)", "number"),
            _field("lifting_equipment", "Lifting equipment"),
            _field("lifting_personnel", "Operator, rigger and signaller names")]),
    "LOTO": _template(
        "Electrical, Mechanical, Hydraulic, Pneumatic, Thermal, Chemical and Gravity energy isolation", [
            BRIEFING, PPE,
            "!Are all energy sources identified, including stored and secondary sources?",
            "!Are affected personnel told about the shutdown?",
            "!Is the equipment shut down using the normal stopping procedure?",
            "!Are all energy isolation points isolated?",
            "!Has each authorised worker applied a personal lock and tag?",
            "!Is stored energy released, drained, blocked or restrained?",
            "!Is zero energy verified by testing and a try-start?",
            "Is a group lock box used where more than one person or team is working?",
            "Are the keys held by the person who applied each lock?",
            "Is a handover arranged if the isolation continues beyond one shift?",
            "Are the steps for removing locks and restoring energy agreed?",
        ], [_field("isolation_references", "Isolation points and lock / tag numbers"),
            _field("zero_energy_verification", "Zero-energy verification method")]),
    "ENERGIZED_ELECTRICAL": _template(
        "Live testing, Troubleshooting, Voltage measurement, Thermography, Work near live parts", [
            BRIEFING,
            "!Is it confirmed that the work cannot be done with the equipment de-energised?",
            "!Are only authorised and qualified electrical personnel assigned?",
            "!Are warning posters displayed (Danger - High Voltage, No Entry)?",
            "!Is arc-rated PPE suitable for the incident energy worn, with rated insulating gloves?",
            "!Are insulated tools and test instruments rated for the voltage and inspected?",
            "!Are shock and arc flash boundaries set and barricaded?",
            "!Are insulating mats, barriers or covers placed on exposed live parts?",
            "!Is a second person trained in CPR and rescue present throughout the work?",
            "Are conductive items such as jewellery and metal tapes removed?",
            "Is the work area dry, well lit and free of obstructions?",
            "!Is the emergency isolation point identified and accessible?",
            "Is a suitable CO2 or dry powder extinguisher available?",
        ], [_field("equipment_location", "Equipment location"),
            _field("circuit_information", "Description of circuit / equipment", "textarea"),
            _field("energized_work", "Description of work", "textarea"),
            _field("justification", "Justification for energized work", "textarea"),
            _field("qualified_personnel", "List of authorized electrical personnel", "textarea"),
            _field("first_aider", "First Aid / CPR person and contact")],
        supervisor="Name of Electrical Qualified Supervisor"),
}
