-- Copyright 2026 Google LLC
--
-- Licensed under the Apache License, Version 2.0 (the "License");
-- you may not use this file except in compliance with the License.
-- You may obtain a copy of the License at
--
--     https://www.apache.org/licenses/LICENSE-2.0
--
-- Unless required by applicable law or agreed to in writing, software
-- distributed under the License is distributed on an "AS IS" BASIS,
-- WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
-- See the License for the specific language governing permissions and
-- limitations under the License.
--
-- BigQuery DDL matching app/mcp/bigquery_store.py (strictly synthetic FHIR R4 demo tables).
-- Replace `${PROJECT_ID}` and `${DATASET}` with your own GCP project and dataset.

CREATE TABLE IF NOT EXISTS `${PROJECT_ID}.${DATASET}.fhir_patients` (
  patient_id STRING NOT NULL,
  given_name STRING NOT NULL,
  age INT64 NOT NULL,
  note STRING NOT NULL,
  synthetic BOOL NOT NULL,
  notice STRING NOT NULL,
  generated_by STRING NOT NULL,
  seed INT64 NOT NULL,
  start_date DATE NOT NULL,
  end_date DATE NOT NULL,
  days_count INT64 NOT NULL,
  goals_json STRING NOT NULL,
  medication_json STRING NOT NULL,
  units_json STRING NOT NULL,
  planted_patterns_json STRING NOT NULL
);

CREATE TABLE IF NOT EXISTS `${PROJECT_ID}.${DATASET}.fhir_observations` (
  observation_id STRING NOT NULL,
  patient_id STRING NOT NULL,
  effective_date DATE NOT NULL,
  metric_key STRING NOT NULL,
  loinc_code STRING NOT NULL,
  loinc_display STRING NOT NULL,
  value_quantity FLOAT64 NOT NULL,
  unit STRING NOT NULL
)
PARTITION BY effective_date
CLUSTER BY patient_id, loinc_code;

CREATE TABLE IF NOT EXISTS `${PROJECT_ID}.${DATASET}.fhir_sleep_nights` (
  observation_id STRING NOT NULL,
  patient_id STRING NOT NULL,
  effective_date DATE NOT NULL,
  loinc_code STRING NOT NULL,
  hours FLOAT64 NOT NULL,
  deep FLOAT64 NOT NULL,
  rem FLOAT64 NOT NULL,
  light FLOAT64 NOT NULL,
  awake FLOAT64 NOT NULL,
  bedtime STRING NOT NULL,
  wake STRING NOT NULL
)
PARTITION BY effective_date
CLUSTER BY patient_id;

CREATE TABLE IF NOT EXISTS `${PROJECT_ID}.${DATASET}.fhir_medication_statements` (
  statement_id STRING NOT NULL,
  patient_id STRING NOT NULL,
  effective_date DATE NOT NULL,
  medication_id STRING NOT NULL,
  medication_name STRING NOT NULL,
  schedule STRING NOT NULL,
  status STRING NOT NULL
)
PARTITION BY effective_date
CLUSTER BY patient_id;

CREATE TABLE IF NOT EXISTS `${PROJECT_ID}.${DATASET}.fhir_workouts` (
  workout_id STRING NOT NULL,
  patient_id STRING NOT NULL,
  effective_date DATE NOT NULL,
  workout_type STRING NOT NULL,
  minutes INT64 NOT NULL
)
PARTITION BY effective_date
CLUSTER BY patient_id;
