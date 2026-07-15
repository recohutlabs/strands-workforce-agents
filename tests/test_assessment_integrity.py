from strands_workforce.assessment import AssessmentOperations


DATA_DERIVED_SQL = """
WITH monthly AS (
    SELECT
        service,
        SUM(CASE WHEN month = '2026-06' THEN amount ELSE 0 END) AS june,
        SUM(CASE WHEN month = '2026-07' THEN amount ELSE 0 END) AS july
    FROM aws_costs
    GROUP BY service
)
SELECT
    service,
    ROUND((july - june) * 100.0 / june, 1) AS growth_pct
FROM monthly
WHERE july >= june * 1.2
ORDER BY service
"""


def test_hardcoded_expected_rows_do_not_demonstrate_sql_skill() -> None:
    hardcoded_answer = """
    SELECT 'EC2' AS service, 35.0 AS growth_pct
    UNION ALL
    SELECT 'Redshift' AS service, 30.0 AS growth_pct
    ORDER BY service
    """

    result = AssessmentOperations._evaluate_sql(hardcoded_answer)

    assert result["passed"] is False


def test_data_derived_query_passes_generated_fixtures() -> None:
    result = AssessmentOperations._evaluate_sql(DATA_DERIVED_SQL)

    assert result["passed"] is True
    assert result["score"] == 1.0
