from django.contrib.postgres.constraints import ExclusionConstraint
from django.contrib.postgres.fields.ranges import RangeOperators
from django.db import migrations
from django.db.models import F, Func


class TsRange(Func):
    function = "tstzrange"
    arity = 2


class Migration(migrations.Migration):
    dependencies = [
        ("jobs", "0005_slot_duration_constraints"),
    ]

    operations = [
        migrations.RunSQL(
            "CREATE EXTENSION IF NOT EXISTS btree_gist;",
            reverse_sql=migrations.RunSQL.noop,
        ),
        migrations.AddConstraint(
            model_name="slot",
            constraint=ExclusionConstraint(
                name="slot_no_overlap_per_employer",
                expressions=[
                    ("employer", RangeOperators.EQUAL),
                    (TsRange(F("start_time"), F("end_time")), RangeOperators.OVERLAPS),
                ],
            ),
        ),
    ]