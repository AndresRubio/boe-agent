-- 0049_english_names.sql
--
-- Renames every table, column, constraint and index to English, turns the stored status words, error
-- names and alert keys into English, and creates the views and functions again under their new names.
-- Free text stays in Spanish: the rest of an error, the notes in `detail`, the step names in
-- `runs.tallies`, and so do the parser versions.
-- No row is added or removed, and no amount, date or hash changes.
--
-- Hashes stay valid because the code computes them over the names used before this file
-- (`parsing/grants.py`, `HASHED_AS`). Rights granted on views and functions are lost when they are
-- dropped: apply `deploy/pipeline_role.sql` again afterwards.
--
-- Words: docs/glossary.md. Design: docs/storage.md.

-- Stored figures, views and functions are dropped here and created again below, in English.
DROP MATERIALIZED VIEW mv_metrica_pyme;
DROP MATERIALIZED VIEW mv_metrica_solapamiento;
DROP MATERIALIZED VIEW mv_metrica_pares_repetidos;
DROP MATERIALIZED VIEW mv_metrica_dependencia_beneficiario;
DROP MATERIALIZED VIEW mv_metrica_concentracion_convocante;
DROP MATERIALIZED VIEW mv_cobertura_paginas;
DROP MATERIALIZED VIEW mv_cobertura;
DROP MATERIALIZED VIEW mv_metrica_ruta;
DROP MATERIALIZED VIEW mv_metrica_cpv;
DROP MATERIALIZED VIEW mv_metrica_procedimiento;
DROP MATERIALIZED VIEW mv_metrica_pares_organo_adjudicatario;
DROP MATERIALIZED VIEW mv_metrica_dependencia_adjudicatario;
DROP MATERIALIZED VIEW mv_metrica_concentracion_organo_top3;
DROP MATERIALIZED VIEW mv_metrica_concentracion_organo;
DROP MATERIALIZED VIEW mv_metrica_fin_de_mes;
DROP MATERIALIZED VIEW mv_metrica_composicion;
DROP VIEW v_metrica_solapamiento;
DROP VIEW v_metrica_pares_repetidos;
DROP VIEW v_metrica_dependencia_beneficiario;
DROP VIEW v_metrica_concentracion_convocante;
DROP VIEW v_cobertura;
DROP VIEW v_metrica_pyme;
DROP VIEW v_cobertura_paginas;
DROP VIEW v_retraso_convocante;
DROP VIEW v_retraso_publicacion;
DROP VIEW v_concesion_clave;
DROP VIEW v_ventanas_barridas;
DROP VIEW v_metrica_ruta;
DROP VIEW v_metrica_fin_de_mes;
DROP VIEW v_metrica_composicion;
DROP VIEW v_metrica_cpv;
DROP VIEW v_adjudicacion_pyme;
DROP VIEW v_metrica_pares_organo_adjudicatario;
DROP VIEW v_metrica_dependencia_adjudicatario;
DROP VIEW v_metrica_concentracion_organo_top3;
DROP VIEW v_metrica_procedimiento;
DROP VIEW v_metrica_concentracion_organo;
DROP VIEW v_ruta_convocatoria;
DROP VIEW v_recorte_l0;
DROP VIEW v_cpv_anuncio;
DROP VIEW v_periodo;
DROP VIEW v_anuncio_publicado;
DROP VIEW v_adjudicacion;
DROP VIEW v_concesion_rollup;
DROP INDEX entidad_nombre_busqueda_idx;
DROP INDEX contrato_busqueda_idx;
DROP INDEX contrato_vigente_unico;
DROP INDEX entidad_busqueda_idx;
DROP INDEX convocante_grafia_busqueda_idx;
DROP INDEX organo_grafia_busqueda_idx;
DROP INDEX concesion_busqueda_idx;
DROP FUNCTION buscar_convocantes(text);
DROP FUNCTION buscar_convocatorias(text);
DROP FUNCTION buscar_entidades(text);
DROP FUNCTION buscar_organos(text);
DROP FUNCTION clave_adjudicatario(text, text);
DROP FUNCTION normalizar_busqueda(text);
DROP FUNCTION buscar_adjudicatarios(text);

-- These checks list stored status words, which change language with their columns.
ALTER TABLE contrato_cuarentena DROP CONSTRAINT contrato_cuarentena_l0_documentos_fk;
ALTER TABLE cola_de_trabajo DROP CONSTRAINT cola_de_trabajo_en_curso_lleva_reclamada_en;
ALTER TABLE cola_de_trabajo DROP CONSTRAINT cola_de_trabajo_estado_en_el_conjunto_cerrado;
ALTER TABLE conteos_dia DROP CONSTRAINT conteos_dia_accion_coherente;
ALTER TABLE conteos_dia DROP CONSTRAINT conteos_dia_accion_valida;
ALTER TABLE contrato_cuarentena DROP CONSTRAINT contrato_cuarentena_invariante_conocido;
ALTER TABLE corrida DROP CONSTRAINT corrida_resultado_en_el_conjunto;
ALTER TABLE corrida_fuente DROP CONSTRAINT corrida_fuente_parada_en_el_conjunto;
ALTER TABLE cuarentena DROP CONSTRAINT cuarentena_invariante_valido;
ALTER TABLE entidad DROP CONSTRAINT entidad_tipo_en_el_conjunto_cerrado;
ALTER TABLE l0_documentos DROP CONSTRAINT l0_documentos_endpoint_conocido;
ALTER TABLE l0_documentos DROP CONSTRAINT l0_documentos_prefijo_concuerda_con_endpoint;
ALTER TABLE observaciones_boe DROP CONSTRAINT observaciones_boe_desenlace_coherente;
ALTER TABLE observaciones_boe DROP CONSTRAINT observaciones_boe_desenlace_valido;
ALTER TABLE publicacion DROP CONSTRAINT publicacion_destino_en_el_conjunto;
ALTER TABLE ruta_convocatoria DROP CONSTRAINT ruta_convocatoria_clase_es_una_de_las_cuatro;

ALTER TABLE actividades RENAME TO activities;
ALTER TABLE activities RENAME COLUMN descripcion TO description;
ALTER TABLE activities RENAME CONSTRAINT actividades_valid_to_no_precede_a_valid_from TO activities_valid_to_not_before_valid_from;
ALTER INDEX actividades_id_actual_idx RENAME TO activities_id_current_idx;

ALTER TABLE beneficiarios RENAME TO beneficiary_types;
ALTER TABLE beneficiary_types RENAME COLUMN descripcion TO description;
ALTER TABLE beneficiary_types RENAME CONSTRAINT beneficiarios_valid_to_no_precede_a_valid_from TO beneficiary_types_valid_to_not_before_valid_from;
ALTER INDEX beneficiarios_id_actual_idx RENAME TO beneficiary_types_id_current_idx;

ALTER TABLE cola_de_trabajo RENAME TO work_queue;
ALTER TABLE work_queue RENAME COLUMN fuente TO source;
ALTER TABLE work_queue RENAME COLUMN ventana TO day_window;
ALTER TABLE work_queue RENAME COLUMN estado TO state;
ALTER TABLE work_queue RENAME COLUMN intentos TO attempts;
ALTER TABLE work_queue RENAME COLUMN ultimo_error TO last_error;
ALTER TABLE work_queue RENAME COLUMN disponible_en TO available_at;
ALTER TABLE work_queue RENAME COLUMN reclamada_en TO claimed_at;
ALTER TABLE work_queue RENAME COLUMN actualizado_en TO updated_at;
ALTER TABLE work_queue RENAME CONSTRAINT cola_de_trabajo_error_no_vacio TO work_queue_error_not_empty;
ALTER TABLE work_queue RENAME CONSTRAINT cola_de_trabajo_fuente_en_el_conjunto_cerrado TO work_queue_source_in_closed_set;
ALTER TABLE work_queue RENAME CONSTRAINT cola_de_trabajo_intentos_no_negativos TO work_queue_attempts_not_negative;
ALTER TABLE work_queue RENAME CONSTRAINT cola_de_trabajo_pkey TO work_queue_pkey;
ALTER TABLE work_queue RENAME CONSTRAINT cola_de_trabajo_ventana_es_iso TO work_queue_window_is_iso;
-- Its filter names the old states; created again once the words are translated.
DROP INDEX cola_de_trabajo_reclamable_idx;

ALTER TABLE concesion RENAME TO grants;
ALTER TABLE grants RENAME COLUMN cod_concesion TO grant_code;
ALTER TABLE grants RENAME COLUMN fecha_concesion TO grant_date;
ALTER TABLE grants RENAME COLUMN fecha_alta TO registration_date;
ALTER TABLE grants RENAME COLUMN nif_beneficiario TO beneficiary_nif;
ALTER TABLE grants RENAME COLUMN beneficiario_raw TO beneficiary_raw;
ALTER TABLE grants RENAME COLUMN id_persona TO person_id;
ALTER TABLE grants RENAME COLUMN importe TO face_amount;
ALTER TABLE grants RENAME COLUMN ayuda_equivalente TO aid_equivalent;
ALTER TABLE grants RENAME COLUMN ayuda_supera_importe TO aid_exceeds_face_amount;
ALTER TABLE grants RENAME COLUMN instrumento TO instrument;
ALTER TABLE grants RENAME COLUMN instrumento_raw TO instrument_raw;
ALTER TABLE grants RENAME COLUMN id_convocatoria TO call_id;
ALTER TABLE grants RENAME COLUMN numero_convocatoria TO call_number;
ALTER TABLE grants RENAME COLUMN convocatoria TO call_title;
ALTER TABLE grants RENAME COLUMN descripcion_cooficial TO co_official_description;
ALTER TABLE grants RENAME COLUMN nivel1 TO level1;
ALTER TABLE grants RENAME COLUMN nivel2 TO level2;
ALTER TABLE grants RENAME COLUMN nivel3 TO level3;
ALTER TABLE grants RENAME COLUMN codigo_invente TO invente_code;
ALTER TABLE grants RENAME COLUMN tiene_proyecto TO has_project;
ALTER TABLE grants RENAME COLUMN fila_hash TO row_hash;
ALTER TABLE grants RENAME COLUMN retraso_publicacion TO publication_delay;
ALTER TABLE grants RENAME CONSTRAINT concesion_bandera_coherente TO grants_flag_coherent;
ALTER TABLE grants RENAME CONSTRAINT concesion_beneficiario_no_enmascarado TO grants_beneficiary_not_masked;
ALTER TABLE grants RENAME CONSTRAINT concesion_beneficiario_no_vacio TO grants_beneficiary_not_empty;
ALTER TABLE grants RENAME CONSTRAINT concesion_cod_concesion_no_vacio TO grants_grant_code_not_empty;
ALTER TABLE grants RENAME CONSTRAINT concesion_convocatoria_no_vacio TO grants_call_not_empty;
ALTER TABLE grants RENAME CONSTRAINT concesion_fila_hash_es_sha256_hex TO grants_row_hash_is_sha256_hex;
ALTER TABLE grants RENAME CONSTRAINT concesion_hash_es_sha256_hex TO grants_hash_is_sha256_hex;
ALTER TABLE grants RENAME CONSTRAINT concesion_id_persona_positivo TO grants_person_id_positive;
ALTER TABLE grants RENAME CONSTRAINT concesion_importes_no_negativos TO grants_amounts_not_negative;
ALTER TABLE grants RENAME CONSTRAINT concesion_instrumento_raw_no_vacio TO grants_instrument_raw_not_empty;
ALTER TABLE grants RENAME CONSTRAINT concesion_nif_beneficiario_no_enmascarado TO grants_beneficiary_nif_not_masked;
ALTER TABLE grants RENAME CONSTRAINT concesion_nif_beneficiario_no_vacio TO grants_beneficiary_nif_not_empty;
ALTER TABLE grants RENAME CONSTRAINT concesion_nivel1_no_vacio TO grants_level1_not_empty;
ALTER TABLE grants RENAME CONSTRAINT concesion_nivel2_no_vacio TO grants_level2_not_empty;
ALTER TABLE grants RENAME CONSTRAINT concesion_nivel3_no_vacio TO grants_level3_not_empty;
ALTER TABLE grants RENAME CONSTRAINT concesion_numero_convocatoria_no_vacio TO grants_call_number_not_empty;
ALTER TABLE grants RENAME CONSTRAINT concesion_parser_version_no_vacio TO grants_parser_version_not_empty;
ALTER TABLE grants RENAME CONSTRAINT concesion_pkey TO grants_pkey;
ALTER TABLE grants RENAME CONSTRAINT concesion_source_url_no_vacio TO grants_source_url_not_empty;
ALTER TABLE grants RENAME CONSTRAINT concesion_vigencia_coherente TO grants_validity_coherent;
ALTER INDEX concesion_id_actual_idx RENAME TO grants_id_current_idx;
ALTER INDEX concesion_id_persona_con_nif_actual_idx RENAME TO grants_person_id_with_nif_current_idx;
ALTER INDEX concesion_fecha_concesion_actual_idx RENAME TO grants_grant_date_current_idx;
ALTER INDEX concesion_id_persona_sin_nif_actual_idx RENAME TO grants_person_id_without_nif_current_idx;
ALTER INDEX concesion_por_codigo_idx RENAME TO grants_by_code_idx;
ALTER SEQUENCE concesion_version_id_seq RENAME TO grants_version_id_seq;

ALTER TABLE conteos_dia RENAME TO daily_counts;
ALTER TABLE daily_counts RENAME COLUMN fuente TO source;
ALTER TABLE daily_counts RENAME COLUMN ventana TO day_window;
ALTER TABLE daily_counts RENAME COLUMN observado_en TO observed_at;
ALTER TABLE daily_counts RENAME COLUMN error_accion TO error_action;
ALTER TABLE daily_counts RENAME COLUMN accion TO action;
ALTER TABLE daily_counts RENAME CONSTRAINT conteos_dia_conteo_xor_error TO daily_counts_count_xor_error;
ALTER TABLE daily_counts RENAME CONSTRAINT conteos_dia_error_accion_no_vacio TO daily_counts_error_action_not_empty;
ALTER TABLE daily_counts RENAME CONSTRAINT conteos_dia_error_no_vacio TO daily_counts_error_not_empty;
ALTER TABLE daily_counts RENAME CONSTRAINT conteos_dia_grano TO daily_counts_grain;
ALTER TABLE daily_counts RENAME CONSTRAINT conteos_dia_pkey TO daily_counts_pkey;
ALTER TABLE daily_counts RENAME CONSTRAINT conteos_dia_total_elements_positivo TO daily_counts_total_elements_positive;
ALTER TABLE daily_counts RENAME CONSTRAINT conteos_dia_ventana_es_iso TO daily_counts_window_is_iso;
ALTER SEQUENCE conteos_dia_id_seq RENAME TO daily_counts_id_seq;

ALTER TABLE contrato RENAME TO contracts;
ALTER TABLE contracts RENAME COLUMN documento_id TO document_id;
ALTER TABLE contracts RENAME COLUMN lote TO lot;
ALTER TABLE contracts RENAME COLUMN adjudicatario_raw TO awardee_raw;
ALTER TABLE contracts RENAME COLUMN nif_adjudicatario TO awardee_nif;
ALTER TABLE contracts RENAME COLUMN importe_adjudicacion TO award_amount;
ALTER TABLE contracts RENAME COLUMN fila_hash TO row_hash;
ALTER TABLE contracts RENAME COLUMN nif_organo TO buyer_nif;
ALTER TABLE contracts RENAME COLUMN organo_raw TO buyer_raw;
ALTER TABLE contracts RENAME COLUMN nuts_organo TO buyer_nuts;
ALTER TABLE contracts RENAME COLUMN departamento_codigo TO department_code;
ALTER TABLE contracts RENAME COLUMN departamento_raw TO department_raw;
ALTER TABLE contracts RENAME COLUMN procedimiento_codigo TO procedure_code;
ALTER TABLE contracts RENAME COLUMN procedimiento_raw TO procedure_raw;
ALTER TABLE contracts RENAME COLUMN tipo_contrato_codigo TO contract_type_code;
ALTER TABLE contracts RENAME COLUMN tipo_contrato_raw TO contract_type_raw;
ALTER TABLE contracts RENAME COLUMN cpv_codigos TO cpv_codes;
ALTER TABLE contracts RENAME COLUMN es_pyme TO is_sme;
ALTER TABLE contracts RENAME CONSTRAINT contrato_adjudicatario_no_vacio TO contracts_awardee_not_empty;
ALTER TABLE contracts RENAME CONSTRAINT contrato_cpv_codigos_no_vacio TO contracts_cpv_codes_not_empty;
ALTER TABLE contracts RENAME CONSTRAINT contrato_cpv_raw_no_vacio TO contracts_cpv_raw_not_empty;
ALTER TABLE contracts RENAME CONSTRAINT contrato_departamento_codigo_no_vacio TO contracts_department_code_not_empty;
ALTER TABLE contracts RENAME CONSTRAINT contrato_departamento_raw_no_vacio TO contracts_department_raw_not_empty;
ALTER TABLE contracts RENAME CONSTRAINT contrato_documento_es_un_anuncio TO contracts_document_is_a_notice;
ALTER TABLE contracts RENAME CONSTRAINT contrato_es_pyme_solo_si TO contracts_is_sme_only_if;
ALTER TABLE contracts RENAME CONSTRAINT contrato_fila_hash_es_sha256_hex TO contracts_row_hash_is_sha256_hex;
ALTER TABLE contracts RENAME CONSTRAINT contrato_importe_no_negativo TO contracts_amount_not_negative;
ALTER TABLE contracts RENAME CONSTRAINT contrato_lote_es_numerico TO contracts_lot_is_numeric;
ALTER TABLE contracts RENAME CONSTRAINT contrato_nif_adjudicatario_no_vacio TO contracts_awardee_nif_not_empty;
ALTER TABLE contracts RENAME CONSTRAINT contrato_nif_organo_no_vacio TO contracts_buyer_nif_not_empty;
ALTER TABLE contracts RENAME CONSTRAINT contrato_nuts_organo_no_vacio TO contracts_buyer_nuts_not_empty;
ALTER TABLE contracts RENAME CONSTRAINT contrato_organo_raw_no_vacio TO contracts_buyer_raw_not_empty;
ALTER TABLE contracts RENAME CONSTRAINT contrato_parser_version_no_vacio TO contracts_parser_version_not_empty;
ALTER TABLE contracts RENAME CONSTRAINT contrato_pkey TO contracts_pkey;
ALTER TABLE contracts RENAME CONSTRAINT contrato_procedimiento_codigo_no_vacio TO contracts_procedure_code_not_empty;
ALTER TABLE contracts RENAME CONSTRAINT contrato_procedimiento_raw_no_vacio TO contracts_procedure_raw_not_empty;
ALTER TABLE contracts RENAME CONSTRAINT contrato_source_url_no_vacio TO contracts_source_url_not_empty;
ALTER TABLE contracts RENAME CONSTRAINT contrato_tipo_contrato_codigo_no_vacio TO contracts_contract_type_code_not_empty;
ALTER TABLE contracts RENAME CONSTRAINT contrato_tipo_contrato_raw_no_vacio TO contracts_contract_type_raw_not_empty;
ALTER TABLE contracts RENAME CONSTRAINT contrato_vigencia_coherente TO contracts_validity_coherent;
ALTER INDEX contrato_por_nif RENAME TO contracts_by_nif;
ALTER SEQUENCE contrato_version_id_seq RENAME TO contracts_version_id_seq;

ALTER TABLE contrato_cuarentena RENAME TO contract_quarantine;
ALTER TABLE contract_quarantine RENAME COLUMN fuente TO source;
ALTER TABLE contract_quarantine RENAME COLUMN ventana TO day_window;
ALTER TABLE contract_quarantine RENAME COLUMN documento_id TO document_id;
ALTER TABLE contract_quarantine RENAME COLUMN invariante TO invariant;
ALTER TABLE contract_quarantine RENAME COLUMN detalle TO detail;
ALTER TABLE contract_quarantine RENAME COLUMN parcial TO partial;
ALTER TABLE contract_quarantine RENAME COLUMN detectada_en TO detected_at;
ALTER TABLE contract_quarantine RENAME COLUMN resuelta_en TO resolved_at;
ALTER TABLE contract_quarantine RENAME CONSTRAINT contrato_cuarentena_detalle_no_vacio TO contract_quarantine_detail_not_empty;
ALTER TABLE contract_quarantine RENAME CONSTRAINT contrato_cuarentena_endpoint_no_vacio TO contract_quarantine_endpoint_not_empty;
ALTER TABLE contract_quarantine RENAME CONSTRAINT contrato_cuarentena_fuente_no_vacio TO contract_quarantine_source_not_empty;
ALTER TABLE contract_quarantine RENAME CONSTRAINT contrato_cuarentena_grano TO contract_quarantine_grain;
ALTER TABLE contract_quarantine RENAME CONSTRAINT contrato_cuarentena_parser_version_no_vacio TO contract_quarantine_parser_version_not_empty;
ALTER TABLE contract_quarantine RENAME CONSTRAINT contrato_cuarentena_pkey TO contract_quarantine_pkey;
ALTER TABLE contract_quarantine RENAME CONSTRAINT contrato_cuarentena_resuelta_despues TO contract_quarantine_resolved_after;
ALTER TABLE contract_quarantine RENAME CONSTRAINT contrato_cuarentena_ventana_es_fecha_iso TO contract_quarantine_window_is_iso_date;
ALTER INDEX contrato_cuarentena_pendiente RENAME TO contract_quarantine_pending;
ALTER SEQUENCE contrato_cuarentena_id_seq RENAME TO contract_quarantine_id_seq;

ALTER TABLE convocante RENAME TO grantors;
ALTER TABLE grantors RENAME COLUMN nivel1 TO level1;
ALTER TABLE grantors RENAME COLUMN nivel2 TO level2;
ALTER TABLE grantors RENAME COLUMN nivel3 TO level3;
ALTER TABLE grantors RENAME COLUMN clave TO key;
ALTER TABLE grantors RENAME COLUMN codigo_invente TO invente_code;
ALTER TABLE grantors RENAME COLUMN concesiones_vigentes TO current_grants;
ALTER TABLE grantors RENAME COLUMN ayuda_equivalente_vigente TO current_aid_equivalent;
ALTER TABLE grantors RENAME COLUMN grafias TO spellings;
ALTER TABLE grantors RENAME CONSTRAINT convocante_ayuda_finita TO grantors_aid_finite;
ALTER TABLE grantors RENAME CONSTRAINT convocante_clave_unica TO grantors_key_unique;
ALTER TABLE grantors RENAME CONSTRAINT convocante_codigo_invente_no_vacio TO grantors_invente_code_not_empty;
ALTER TABLE grantors RENAME CONSTRAINT convocante_concesiones_no_negativas TO grantors_grants_not_negative;
ALTER TABLE grantors RENAME CONSTRAINT convocante_grafias_positivas TO grantors_spellings_positive;
ALTER TABLE grantors RENAME CONSTRAINT convocante_nivel1_no_vacio TO grantors_level1_not_empty;
ALTER TABLE grantors RENAME CONSTRAINT convocante_nivel2_no_vacio TO grantors_level2_not_empty;
ALTER TABLE grantors RENAME CONSTRAINT convocante_nivel3_no_vacio TO grantors_level3_not_empty;
ALTER TABLE grantors RENAME CONSTRAINT convocante_niveles_sin_marcas TO grantors_levels_no_markers;
ALTER TABLE grantors RENAME CONSTRAINT convocante_pkey TO grantors_pkey;
ALTER SEQUENCE convocante_id_seq RENAME TO grantors_id_seq;

ALTER TABLE convocante_grafia RENAME TO grantor_spellings;
ALTER TABLE grantor_spellings RENAME COLUMN convocante_id TO grantor_id;
ALTER TABLE grantor_spellings RENAME COLUMN nivel1_raw TO level1_raw;
ALTER TABLE grantor_spellings RENAME COLUMN nivel2_raw TO level2_raw;
ALTER TABLE grantor_spellings RENAME COLUMN nivel3_raw TO level3_raw;
ALTER TABLE grantor_spellings RENAME COLUMN clave_grafia TO spelling_key;
ALTER TABLE grantor_spellings RENAME COLUMN veces TO occurrences;
ALTER TABLE grantor_spellings RENAME CONSTRAINT convocante_grafia_convocante_id_fkey TO grantor_spellings_grantor_id_fkey;
ALTER TABLE grantor_spellings RENAME CONSTRAINT convocante_grafia_grano TO grantor_spellings_grain;
ALTER TABLE grantor_spellings RENAME CONSTRAINT convocante_grafia_nivel1_no_vacio TO grantor_spellings_level1_not_empty;
ALTER TABLE grantor_spellings RENAME CONSTRAINT convocante_grafia_nivel2_no_vacio TO grantor_spellings_level2_not_empty;
ALTER TABLE grantor_spellings RENAME CONSTRAINT convocante_grafia_nivel3_no_vacio TO grantor_spellings_level3_not_empty;
ALTER TABLE grantor_spellings RENAME CONSTRAINT convocante_grafia_sin_marcas TO grantor_spellings_no_markers;
ALTER TABLE grantor_spellings RENAME CONSTRAINT convocante_grafia_veces_no_negativas TO grantor_spellings_times_not_negative;
ALTER INDEX convocante_grafia_por_triple RENAME TO grantor_spellings_by_triple;

ALTER TABLE corrida RENAME TO runs;
ALTER TABLE runs RENAME COLUMN maquina TO machine;
ALTER TABLE runs RENAME COLUMN imagen TO image;
ALTER TABLE runs RENAME COLUMN empezada_en TO started_at;
ALTER TABLE runs RENAME COLUMN acabada_en TO finished_at;
ALTER TABLE runs RENAME COLUMN hoy TO today;
ALTER TABLE runs RENAME COLUMN semanal TO weekly;
ALTER TABLE runs RENAME COLUMN resultado TO result;
ALTER TABLE runs RENAME COLUMN copia_de_seguridad TO backup;
ALTER TABLE runs RENAME COLUMN avisos TO alerts;
ALTER TABLE runs RENAME COLUMN cuentas TO tallies;
ALTER TABLE runs RENAME CONSTRAINT corrida_acaba_despues_de_empezar TO runs_end_after_start;
ALTER TABLE runs RENAME CONSTRAINT corrida_maquina_en_el_conjunto TO runs_machine_in_set;
ALTER TABLE runs RENAME CONSTRAINT corrida_pkey TO runs_pkey;
ALTER SEQUENCE corrida_id_seq RENAME TO runs_id_seq;

ALTER TABLE corrida_fuente RENAME TO run_sources;
ALTER TABLE run_sources RENAME COLUMN corrida_id TO run_id;
ALTER TABLE run_sources RENAME COLUMN fuente TO source;
ALTER TABLE run_sources RENAME COLUMN desde TO since;
ALTER TABLE run_sources RENAME COLUMN hasta TO until;
ALTER TABLE run_sources RENAME COLUMN omitida TO skipped;
ALTER TABLE run_sources RENAME COLUMN pasadas TO passes;
ALTER TABLE run_sources RENAME COLUMN peticiones TO requests;
ALTER TABLE run_sources RENAME COLUMN parada TO stop_reason;
ALTER TABLE run_sources RENAME COLUMN dia_parado TO stopped_day;
ALTER TABLE run_sources RENAME COLUMN dias_cerrados TO closed_days;
ALTER TABLE run_sources RENAME COLUMN dias_hechos TO completed_days;
ALTER TABLE run_sources RENAME COLUMN dias_repaginados TO repaginated_days;
ALTER TABLE run_sources RENAME COLUMN parada_dura TO hard_stop;
ALTER TABLE run_sources RENAME COLUMN corte_de_proyeccion TO projection_cutoff;
ALTER TABLE run_sources RENAME COLUMN proyeccion_terminada TO projection_finished;
ALTER TABLE run_sources RENAME COLUMN sin_proyectar TO unprojected;
ALTER TABLE run_sources RENAME CONSTRAINT corrida_fuente_corrida_id_fkey TO run_sources_run_id_fkey;
ALTER TABLE run_sources RENAME CONSTRAINT corrida_fuente_fuente_en_el_conjunto TO run_sources_source_in_set;
ALTER TABLE run_sources RENAME CONSTRAINT corrida_fuente_pkey TO run_sources_pkey;

ALTER TABLE cuarentena RENAME TO quarantine;
ALTER TABLE quarantine RENAME COLUMN fuente TO source;
ALTER TABLE quarantine RENAME COLUMN ventana TO day_window;
ALTER TABLE quarantine RENAME COLUMN pagina TO page;
ALTER TABLE quarantine RENAME COLUMN posicion TO position;
ALTER TABLE quarantine RENAME COLUMN id_origen TO origin_id;
ALTER TABLE quarantine RENAME COLUMN invariante TO invariant;
ALTER TABLE quarantine RENAME COLUMN detalle TO detail;
ALTER TABLE quarantine RENAME COLUMN parcial TO partial;
ALTER TABLE quarantine RENAME COLUMN detectada_en TO detected_at;
ALTER TABLE quarantine RENAME COLUMN resuelta_en TO resolved_at;
ALTER TABLE quarantine RENAME CONSTRAINT cuarentena_detalle_no_enmascarado TO quarantine_detail_not_masked;
ALTER TABLE quarantine RENAME CONSTRAINT cuarentena_detalle_no_vacio TO quarantine_detail_not_empty;
ALTER TABLE quarantine RENAME CONSTRAINT cuarentena_endpoint_no_vacio TO quarantine_endpoint_not_empty;
ALTER TABLE quarantine RENAME CONSTRAINT cuarentena_fuente_no_vacio TO quarantine_source_not_empty;
ALTER TABLE quarantine RENAME CONSTRAINT cuarentena_grano TO quarantine_grain;
ALTER TABLE quarantine RENAME CONSTRAINT cuarentena_l0_paginas_fk TO quarantine_l0_pages_fk;
ALTER TABLE quarantine RENAME CONSTRAINT cuarentena_page_size_positivo TO quarantine_page_size_positive;
ALTER TABLE quarantine RENAME CONSTRAINT cuarentena_pagina_no_negativa TO quarantine_page_not_negative;
ALTER TABLE quarantine RENAME CONSTRAINT cuarentena_parcial_no_enmascarado TO quarantine_partial_not_masked;
ALTER TABLE quarantine RENAME CONSTRAINT cuarentena_parser_version_no_vacio TO quarantine_parser_version_not_empty;
ALTER TABLE quarantine RENAME CONSTRAINT cuarentena_pkey TO quarantine_pkey;
ALTER TABLE quarantine RENAME CONSTRAINT cuarentena_posicion_no_negativa TO quarantine_position_not_negative;
ALTER TABLE quarantine RENAME CONSTRAINT cuarentena_resuelta_despues TO quarantine_resolved_after;
ALTER TABLE quarantine RENAME CONSTRAINT cuarentena_ventana_es_iso TO quarantine_window_is_iso;
ALTER SEQUENCE cuarentena_id_seq RENAME TO quarantine_id_seq;

ALTER TABLE entidad RENAME TO entities;
ALTER TABLE entities RENAME COLUMN clave TO key;
ALTER TABLE entities RENAME COLUMN id_persona TO person_id;
ALTER TABLE entities RENAME COLUMN forma_juridica TO legal_form;
ALTER TABLE entities RENAME COLUMN es_ute TO is_ute;
ALTER TABLE entities RENAME COLUMN nombre_preferido TO preferred_name;
ALTER TABLE entities RENAME COLUMN nombre_preferido_fuente TO preferred_name_source;
ALTER TABLE entities RENAME COLUMN proyectada_en TO projected_at;
ALTER TABLE entities RENAME COLUMN tipo_entidad TO entity_kind;
ALTER TABLE entities RENAME CONSTRAINT entidad_id_persona_positivo TO entities_person_id_positive;
ALTER TABLE entities RENAME CONSTRAINT entidad_id_persona_unico TO entities_person_id_unique;
ALTER TABLE entities RENAME CONSTRAINT entidad_nif_es_una_forma_publicada TO entities_nif_is_a_published_shape;
ALTER TABLE entities RENAME CONSTRAINT entidad_nombre_preferido_no_enmascarado TO entities_preferred_name_not_masked;
ALTER TABLE entities RENAME CONSTRAINT entidad_nombre_preferido_no_vacio TO entities_preferred_name_not_empty;
ALTER TABLE entities RENAME CONSTRAINT entidad_nombre_preferido_observado TO entities_preferred_name_observed;
ALTER TABLE entities RENAME CONSTRAINT entidad_pkey TO entities_pkey;
ALTER INDEX entidad_por_tipo RENAME TO entities_by_kind;

ALTER TABLE entidad_nombre RENAME TO entity_names;
ALTER TABLE entity_names RENAME COLUMN entidad_clave TO entity_key;
ALTER TABLE entity_names RENAME COLUMN nombre_raw TO name_raw;
ALTER TABLE entity_names RENAME COLUMN fuente TO source;
ALTER TABLE entity_names RENAME COLUMN veces TO occurrences;
ALTER TABLE entity_names RENAME CONSTRAINT entidad_nombre_entidad_fk TO entity_names_entity_fk;
ALTER TABLE entity_names RENAME CONSTRAINT entidad_nombre_fuente_valida TO entity_names_source_valid;
ALTER TABLE entity_names RENAME CONSTRAINT entidad_nombre_grano TO entity_names_grain;
ALTER TABLE entity_names RENAME CONSTRAINT entidad_nombre_pkey TO entity_names_pkey;
ALTER TABLE entity_names RENAME CONSTRAINT entidad_nombre_raw_no_enmascarado TO entity_names_name_raw_not_masked;
ALTER TABLE entity_names RENAME CONSTRAINT entidad_nombre_raw_no_vacio TO entity_names_name_raw_not_empty;
ALTER TABLE entity_names RENAME CONSTRAINT entidad_nombre_veces_no_negativo TO entity_names_times_not_negative;
ALTER SEQUENCE entidad_nombre_id_seq RENAME TO entity_names_id_seq;

ALTER TABLE finalidades RENAME TO purposes;
ALTER TABLE purposes RENAME COLUMN descripcion TO description;
ALTER TABLE purposes RENAME CONSTRAINT finalidades_valid_to_no_precede_a_valid_from TO purposes_valid_to_not_before_valid_from;
ALTER INDEX finalidades_id_actual_idx RENAME TO purposes_id_current_idx;

ALTER TABLE instrumentos RENAME TO instruments;
ALTER TABLE instruments RENAME COLUMN descripcion TO description;
ALTER TABLE instruments RENAME CONSTRAINT instrumentos_valid_to_no_precede_a_valid_from TO instruments_valid_to_not_before_valid_from;
ALTER INDEX instrumentos_id_actual_idx RENAME TO instruments_id_current_idx;

ALTER TABLE l0_documentos RENAME TO l0_documents;
ALTER TABLE l0_documents RENAME COLUMN fuente TO source;
ALTER TABLE l0_documents RENAME COLUMN ventana TO day_window;
ALTER TABLE l0_documents RENAME COLUMN documento_id TO document_id;
ALTER TABLE l0_documents RENAME COLUMN contenido TO content;
ALTER TABLE l0_documents RENAME CONSTRAINT l0_documentos_anio_concuerda_con_ventana TO l0_documents_year_matches_window;
ALTER TABLE l0_documents RENAME CONSTRAINT l0_documentos_contenido_no_vacio TO l0_documents_content_not_empty;
ALTER TABLE l0_documents RENAME CONSTRAINT l0_documentos_grano TO l0_documents_grain;
ALTER TABLE l0_documents RENAME CONSTRAINT l0_documentos_hash_es_sha256_hex TO l0_documents_hash_is_sha256_hex;
ALTER TABLE l0_documents RENAME CONSTRAINT l0_documentos_pkey TO l0_documents_pkey;
ALTER TABLE l0_documents RENAME CONSTRAINT l0_documentos_ventana_es_fecha_iso TO l0_documents_window_is_iso_date;
ALTER INDEX l0_documentos_por_ventana RENAME TO l0_documents_by_window;
ALTER SEQUENCE l0_documentos_id_seq RENAME TO l0_documents_id_seq;

ALTER TABLE l0_paginas RENAME TO l0_pages;
ALTER TABLE l0_pages RENAME COLUMN fuente TO source;
ALTER TABLE l0_pages RENAME COLUMN ventana TO day_window;
ALTER TABLE l0_pages RENAME COLUMN pagina TO page;
ALTER TABLE l0_pages RENAME COLUMN contenido TO content;
ALTER TABLE l0_pages RENAME COLUMN registros TO records;
ALTER TABLE l0_pages RENAME COLUMN registros_descartados TO discarded_records;
ALTER TABLE l0_pages RENAME CONSTRAINT l0_paginas_cabe_en_su_pagina TO l0_pages_fit_in_their_page;
ALTER TABLE l0_pages RENAME CONSTRAINT l0_paginas_descartados_no_negativos TO l0_pages_discarded_not_negative;
ALTER TABLE l0_pages RENAME CONSTRAINT l0_paginas_grano TO l0_pages_grain;
ALTER TABLE l0_pages RENAME CONSTRAINT l0_paginas_hash_es_sha256_hex TO l0_pages_hash_is_sha256_hex;
ALTER TABLE l0_pages RENAME CONSTRAINT l0_paginas_no_excede_la_ventana TO l0_pages_not_beyond_window;
ALTER TABLE l0_pages RENAME CONSTRAINT l0_paginas_page_size_positivo TO l0_pages_page_size_positive;
ALTER TABLE l0_pages RENAME CONSTRAINT l0_paginas_pagina_no_negativa TO l0_pages_page_not_negative;
ALTER TABLE l0_pages RENAME CONSTRAINT l0_paginas_pagina_no_vacia TO l0_pages_page_not_empty;
ALTER TABLE l0_pages RENAME CONSTRAINT l0_paginas_pkey TO l0_pages_pkey;
ALTER TABLE l0_pages RENAME CONSTRAINT l0_paginas_registros_no_negativos TO l0_pages_records_not_negative;
ALTER TABLE l0_pages RENAME CONSTRAINT l0_paginas_total_elements_no_negativo TO l0_pages_total_elements_not_negative;
ALTER TABLE l0_pages RENAME CONSTRAINT l0_paginas_ventana_es_fecha_iso TO l0_pages_window_is_iso_date;
ALTER SEQUENCE l0_paginas_id_seq RENAME TO l0_pages_id_seq;

ALTER TABLE merma_aceptada RENAME TO accepted_shrinkages;
ALTER TABLE accepted_shrinkages RENAME COLUMN fuente TO source;
ALTER TABLE accepted_shrinkages RENAME COLUMN ventana TO day_window;
ALTER TABLE accepted_shrinkages RENAME COLUMN aceptada_en TO accepted_at;
ALTER TABLE accepted_shrinkages RENAME COLUMN motivo TO reason;
ALTER TABLE accepted_shrinkages RENAME CONSTRAINT merma_aceptada_endpoint_no_vacio TO accepted_shrinkages_endpoint_not_empty;
ALTER TABLE accepted_shrinkages RENAME CONSTRAINT merma_aceptada_fuente_no_vacia TO accepted_shrinkages_source_not_empty;
ALTER TABLE accepted_shrinkages RENAME CONSTRAINT merma_aceptada_motivo_no_vacio TO accepted_shrinkages_reason_not_empty;
ALTER TABLE accepted_shrinkages RENAME CONSTRAINT merma_aceptada_pkey TO accepted_shrinkages_pkey;
ALTER TABLE accepted_shrinkages RENAME CONSTRAINT merma_aceptada_total_no_negativo TO accepted_shrinkages_total_not_negative;
ALTER TABLE accepted_shrinkages RENAME CONSTRAINT merma_aceptada_ventana_es_iso TO accepted_shrinkages_window_is_iso;
ALTER INDEX merma_aceptada_por_ventana_idx RENAME TO accepted_shrinkages_by_window_idx;
ALTER SEQUENCE merma_aceptada_id_seq RENAME TO accepted_shrinkages_id_seq;

ALTER TABLE migracion RENAME TO migrations;
ALTER TABLE migrations RENAME COLUMN aplicada_en TO applied_at;
ALTER TABLE migrations RENAME CONSTRAINT migracion_pkey TO migrations_pkey;

ALTER TABLE observaciones_boe RENAME TO boe_observations;
ALTER TABLE boe_observations RENAME COLUMN ventana TO day_window;
ALTER TABLE boe_observations RENAME COLUMN observado_en TO observed_at;
ALTER TABLE boe_observations RENAME COLUMN desenlace TO outcome;
ALTER TABLE boe_observations RENAME COLUMN sumario_id TO summary_id;
ALTER TABLE boe_observations RENAME COLUMN declarados TO declared;
ALTER TABLE boe_observations RENAME COLUMN almacenados TO stored;
ALTER TABLE boe_observations RENAME CONSTRAINT observaciones_boe_almacenados_no_negativo TO boe_observations_stored_not_negative;
ALTER TABLE boe_observations RENAME CONSTRAINT observaciones_boe_declarados_no_negativo TO boe_observations_declared_not_negative;
ALTER TABLE boe_observations RENAME CONSTRAINT observaciones_boe_error_no_vacio TO boe_observations_error_not_empty;
ALTER TABLE boe_observations RENAME CONSTRAINT observaciones_boe_grano TO boe_observations_grain;
ALTER TABLE boe_observations RENAME CONSTRAINT observaciones_boe_pkey TO boe_observations_pkey;
ALTER TABLE boe_observations RENAME CONSTRAINT observaciones_boe_sumario_anio_concuerda_con_ventana TO boe_observations_summary_year_matches_window;
ALTER TABLE boe_observations RENAME CONSTRAINT observaciones_boe_sumario_id_bien_formado TO boe_observations_summary_id_well_formed;
ALTER TABLE boe_observations RENAME CONSTRAINT observaciones_boe_ventana_es_fecha_iso TO boe_observations_window_is_iso_date;
ALTER INDEX observaciones_boe_por_ventana RENAME TO boe_observations_by_window;
ALTER SEQUENCE observaciones_boe_id_seq RENAME TO boe_observations_id_seq;

ALTER TABLE organo RENAME TO buyers;
ALTER TABLE buyers RENAME COLUMN nif_organo TO buyer_nif;
ALTER TABLE buyers RENAME COLUMN departamento_codigo TO department_code;
ALTER TABLE buyers RENAME COLUMN dominio_politica TO policy_domain;
ALTER TABLE buyers RENAME COLUMN contratos_vigentes TO current_contracts;
ALTER TABLE buyers RENAME COLUMN importe_adjudicacion_vigente TO current_award_amount;
ALTER TABLE buyers RENAME COLUMN grafias TO spellings;
ALTER TABLE buyers RENAME CONSTRAINT organo_contratos_no_negativos TO buyers_contracts_not_negative;
ALTER TABLE buyers RENAME CONSTRAINT organo_departamento_codigo_no_vacio TO buyers_department_code_not_empty;
ALTER TABLE buyers RENAME CONSTRAINT organo_dominio_no_negativo TO buyers_domain_not_negative;
ALTER TABLE buyers RENAME CONSTRAINT organo_grafias_positivas TO buyers_spellings_positive;
ALTER TABLE buyers RENAME CONSTRAINT organo_importe_finito TO buyers_amount_finite;
ALTER TABLE buyers RENAME CONSTRAINT organo_nif_no_vacio TO buyers_nif_not_empty;
ALTER TABLE buyers RENAME CONSTRAINT organo_pkey TO buyers_pkey;
ALTER TABLE buyers RENAME CONSTRAINT organo_sin_marcas TO buyers_no_markers;
ALTER INDEX organo_por_dominio RENAME TO buyers_by_domain;

ALTER TABLE ruta_convocatoria RENAME TO call_routes;
ALTER TABLE call_routes RENAME COLUMN id_convocatoria TO call_id;
ALTER TABLE call_routes RENAME COLUMN clase TO route_class;
ALTER TABLE call_routes RENAME COLUMN regla TO rule;
ALTER TABLE call_routes RENAME COLUMN metodo TO method;
ALTER TABLE call_routes RENAME COLUMN clasificado_en TO classified_at;
ALTER TABLE call_routes RENAME CONSTRAINT ruta_convocatoria_metodo_no_vacio TO call_routes_method_not_empty;
ALTER TABLE call_routes RENAME CONSTRAINT ruta_convocatoria_pk TO call_routes_pk;
ALTER TABLE call_routes RENAME CONSTRAINT ruta_convocatoria_regla_no_vacia TO call_routes_rule_not_empty;
ALTER TABLE call_routes RENAME CONSTRAINT ruta_convocatoria_version_no_vacia TO call_routes_version_not_empty;

ALTER TABLE objetivos RENAME TO objectives;
ALTER TABLE objectives RENAME COLUMN descripcion TO description;
ALTER TABLE objectives RENAME CONSTRAINT objetivos_valid_to_no_precede_a_valid_from TO objectives_valid_to_not_before_valid_from;
ALTER INDEX objetivos_id_actual_idx RENAME TO objectives_id_current_idx;

ALTER TABLE organo_grafia RENAME TO buyer_spellings;
ALTER TABLE buyer_spellings RENAME COLUMN nif_organo TO buyer_nif;
ALTER TABLE buyer_spellings RENAME COLUMN organo_raw TO buyer_raw;
ALTER TABLE buyer_spellings RENAME COLUMN departamento_codigo_raw TO department_code_raw;
ALTER TABLE buyer_spellings RENAME COLUMN departamento_raw TO department_raw;
ALTER TABLE buyer_spellings RENAME COLUMN clave_grafia TO spelling_key;
ALTER TABLE buyer_spellings RENAME COLUMN veces TO occurrences;
ALTER TABLE buyer_spellings RENAME CONSTRAINT organo_grafia_departamento_codigo_raw_no_vacio TO buyer_spellings_department_code_raw_not_empty;
ALTER TABLE buyer_spellings RENAME CONSTRAINT organo_grafia_departamento_raw_no_vacio TO buyer_spellings_department_raw_not_empty;
ALTER TABLE buyer_spellings RENAME CONSTRAINT organo_grafia_grano TO buyer_spellings_grain;
ALTER TABLE buyer_spellings RENAME CONSTRAINT organo_grafia_nif_organo_fkey TO buyer_spellings_buyer_nif_fkey;
ALTER TABLE buyer_spellings RENAME CONSTRAINT organo_grafia_nuts_raw_no_vacio TO buyer_spellings_nuts_raw_not_empty;
ALTER TABLE buyer_spellings RENAME CONSTRAINT organo_grafia_organo_raw_no_vacio TO buyer_spellings_buyer_raw_not_empty;
ALTER TABLE buyer_spellings RENAME CONSTRAINT organo_grafia_sin_marcas TO buyer_spellings_no_markers;
ALTER TABLE buyer_spellings RENAME CONSTRAINT organo_grafia_veces_no_negativas TO buyer_spellings_times_not_negative;

ALTER TABLE publicacion RENAME TO publications;
ALTER TABLE publications RENAME COLUMN corrida_id TO run_id;
ALTER TABLE publications RENAME COLUMN destino TO destination;
ALTER TABLE publications RENAME COLUMN hecha_en TO done_at;
ALTER TABLE publications RENAME CONSTRAINT publicacion_corrida_id_fkey TO publications_run_id_fkey;
ALTER TABLE publications RENAME CONSTRAINT publicacion_no_vacia TO publications_not_empty;
ALTER TABLE publications RENAME CONSTRAINT publicacion_pkey TO publications_pkey;

ALTER TABLE recorte_proyectado RENAME TO projected_snapshots;
ALTER TABLE projected_snapshots RENAME COLUMN fuente TO source;
ALTER TABLE projected_snapshots RENAME COLUMN ventana TO day_window;
ALTER TABLE projected_snapshots RENAME COLUMN observada_en TO observed_at;
ALTER TABLE projected_snapshots RENAME COLUMN proyectada_en TO projected_at;
ALTER TABLE projected_snapshots RENAME CONSTRAINT recorte_proyectado_endpoint_no_vacio TO projected_snapshots_endpoint_not_empty;
ALTER TABLE projected_snapshots RENAME CONSTRAINT recorte_proyectado_fuente_no_vacia TO projected_snapshots_source_not_empty;
ALTER TABLE projected_snapshots RENAME CONSTRAINT recorte_proyectado_pkey TO projected_snapshots_pkey;
ALTER TABLE projected_snapshots RENAME CONSTRAINT recorte_proyectado_total_no_negativo TO projected_snapshots_total_not_negative;
ALTER TABLE projected_snapshots RENAME CONSTRAINT recorte_proyectado_ventana_es_iso TO projected_snapshots_window_is_iso;
ALTER INDEX recorte_proyectado_por_ventana_idx RENAME TO projected_snapshots_by_window_idx;
ALTER SEQUENCE recorte_proyectado_id_seq RENAME TO projected_snapshots_id_seq;

ALTER TABLE regiones RENAME TO regions;
ALTER TABLE regions RENAME COLUMN descripcion TO description;
ALTER TABLE regions RENAME COLUMN id_padre TO parent_id;
ALTER TABLE regions RENAME COLUMN nivel TO level;
ALTER TABLE regions RENAME CONSTRAINT regiones_valid_to_no_precede_a_valid_from TO regions_valid_to_not_before_valid_from;
ALTER INDEX regiones_id_actual_idx RENAME TO regions_id_current_idx;

ALTER TABLE reglamentos RENAME TO regulations;
ALTER TABLE regulations RENAME COLUMN descripcion TO description;
ALTER TABLE regulations RENAME CONSTRAINT reglamentos_valid_to_no_precede_a_valid_from TO regulations_valid_to_not_before_valid_from;
ALTER INDEX reglamentos_id_actual_idx RENAME TO regulations_id_current_idx;

ALTER TABLE sectores RENAME TO sectors;
ALTER TABLE sectors RENAME COLUMN descripcion TO description;
ALTER TABLE sectors RENAME CONSTRAINT sectores_valid_to_no_precede_a_valid_from TO sectors_valid_to_not_before_valid_from;
ALTER INDEX sectores_id_actual_idx RENAME TO sectors_id_current_idx;

-- The stored status words.
UPDATE work_queue SET state = CASE state
    WHEN 'pendiente' THEN 'pending'
    WHEN 'en_curso' THEN 'in_progress'
    WHEN 'hecho' THEN 'done'
    WHEN 'fallido' THEN 'failed'
    ELSE state END;
UPDATE daily_counts SET action = CASE action
    WHEN 'ingerida' THEN 'ingested'
    WHEN 'repaginada' THEN 'repaginated'
    WHEN 'sin_cambios' THEN 'unchanged'
    WHEN 'vacia' THEN 'empty'
    WHEN 'fallo' THEN 'failure'
    ELSE action END;
UPDATE contract_quarantine SET invariant = CASE invariant
    WHEN 'xml_ilegible' THEN 'unreadable_xml'
    WHEN 'sin_adjudicatarios' THEN 'no_awardees'
    WHEN 'sin_importe' THEN 'no_amount'
    WHEN 'contrato_incoherente' THEN 'inconsistent_contract'
    ELSE invariant END;
UPDATE runs SET result = CASE result
    WHEN 'al_dia' THEN 'up_to_date'
    WHEN 'incompleta' THEN 'incomplete'
    WHEN 'fallida' THEN 'failed'
    WHEN 'parada_dura' THEN 'hard_stop'
    WHEN 'rechazada' THEN 'refused'
    ELSE result END;
UPDATE run_sources SET stop_reason = CASE stop_reason
    WHEN 'bloqueo' THEN 'blocked'
    WHEN 'tope' THEN 'cap'
    WHEN 'fallos_seguidos' THEN 'consecutive_failures'
    ELSE stop_reason END;
UPDATE run_sources SET skipped = CASE skipped
    WHEN 'bloqueo de hoy' THEN 'blocked today'
    WHEN 'cola vacía' THEN 'empty queue'
    ELSE skipped END;
UPDATE quarantine SET invariant = CASE invariant
    WHEN 'instrumento_desconocido' THEN 'unknown_instrument'
    WHEN 'campo_obligatorio_ausente' THEN 'missing_required_field'
    WHEN 'tipo_invalido' THEN 'invalid_type'
    WHEN 'fecha_invalida' THEN 'invalid_date'
    WHEN 'valor_fuera_de_rango' THEN 'value_out_of_range'
    ELSE invariant END;
UPDATE entities SET entity_kind = CASE entity_kind
    WHEN 'empresa' THEN 'company'
    WHEN 'sin_animo_lucro' THEN 'nonprofit'
    WHEN 'administracion' THEN 'administration'
    WHEN 'otros' THEN 'other'
    WHEN 'sin_clasificar' THEN 'unclassified'
    ELSE entity_kind END;
UPDATE l0_documents SET endpoint = CASE endpoint
    WHEN 'sumario' THEN 'summary'
    WHEN 'anuncio' THEN 'notice'
    ELSE endpoint END;
UPDATE boe_observations SET outcome = CASE outcome
    WHEN 'completo' THEN 'complete'
    WHEN 'incompleto' THEN 'incomplete'
    WHEN 'sin_5a' THEN 'no_5a'
    WHEN 'sin_edicion' THEN 'no_edition'
    WHEN 'fallo' THEN 'failure'
    ELSE outcome END;
UPDATE publications SET destination = CASE destination
    WHEN 'volcado' THEN 'dump'
    WHEN 'copia_local' THEN 'local_copy'
    ELSE destination END;
UPDATE call_routes SET route_class = CASE route_class
    WHEN 'concesion_directa' THEN 'direct_award'
    WHEN 'concurrencia_competitiva' THEN 'competitive'
    WHEN 'convenio' THEN 'agreement'
    WHEN 'sin_determinar' THEN 'undetermined'
    ELSE route_class END;
UPDATE call_routes SET rule = 'none' WHERE rule = 'ninguna';
UPDATE contract_quarantine SET endpoint = 'notice' WHERE endpoint = 'anuncio';

-- Stored errors begin with the name of the program's error class, and an alert key is made of words, a class
-- and data between colons. The code compares both, so they change with it.
CREATE TEMP TABLE renamed_class (old text PRIMARY KEY, new text NOT NULL) ON COMMIT DROP;
INSERT INTO renamed_class VALUES
    ('AceptacionInvalida', 'InvalidAcceptance'),
    ('AusenciaEsperada', 'ExpectedAbsence'),
    ('BeneficiarioAusente', 'MissingBeneficiary'),
    ('BloqueoWAF', 'WAFBlock'),
    ('CeldaIncoherente', 'InconsistentCell'),
    ('ClienteParado', 'StoppedClient'),
    ('CoberturaIrreconciliable', 'IrreconcilableCoverage'),
    ('ConfiguracionIncompleta', 'IncompleteSettings'),
    ('ConjuntoSinEtiquetar', 'UnlabelledSet'),
    ('ContenidoAlterado', 'AlteredContent'),
    ('ContratoIncoherente', 'InconsistentContract'),
    ('CopiaDistinta', 'DifferentCopy'),
    ('CorridaEnCurso', 'RunInProgress'),
    ('CorridaInterrumpida', 'RunInterrupted'),
    ('CuarentenaExcesiva', 'ExcessiveQuarantine'),
    ('CuotaDeCuarentenaDeRangoExcedida', 'RangeQuarantineShareExceeded'),
    ('DiaAjenoIlegible', 'UnreadableForeignDay'),
    ('DiaEnteroEnCuarentena', 'WholeDayQuarantined'),
    ('DimensionIncoherente', 'InconsistentDimension'),
    ('DimensionMenguada', 'ShrunkDimension'),
    ('DimensionVacia', 'EmptyDimension'),
    ('DocumentoIncoherente', 'InconsistentDocument'),
    ('DocumentoInesperado', 'UnexpectedDocument'),
    ('DsnAusente', 'MissingDsn'),
    ('EntidadSinGrafiaRetenible', 'EntityWithoutRetainableSpelling'),
    ('ErrorFuente', 'SourceError'),
    ('ErrorIngesta', 'IngestError'),
    ('EsquemaIncompleto', 'IncompleteSchema'),
    ('FilaIncoherente', 'InconsistentRow'),
    ('FiltroDeFechaIgnorado', 'DateFilterIgnored'),
    ('FiltroDeNifIgnorado', 'NifFilterIgnored'),
    ('IdPersonaNoPositivo', 'NonPositivePersonId'),
    ('IdRepetido', 'DuplicateId'),
    ('JerarquiaRota', 'BrokenHierarchy'),
    ('LoteConIdDuplicado', 'BatchWithDuplicateId'),
    ('LoteMenguado', 'ShrunkBatch'),
    ('LoteVacio', 'EmptyBatch'),
    ('MedidaImposible', 'ImpossibleMeasure'),
    ('MigracionAlterada', 'AlteredMigration'),
    ('NoEsUnaFormalizacion', 'NotAFormalization'),
    ('ObservacionIncoherente', 'InconsistentObservation'),
    ('PaginaIncoherente', 'InconsistentPage'),
    ('PaginacionIncompleta', 'IncompletePagination'),
    ('ParadaDelRango', 'RangeStop'),
    ('ParadaDura', 'HardStop'),
    ('PersonaFisicaEnL0', 'NaturalPersonInL0'),
    ('PersonaFisicaEnL1', 'NaturalPersonInL1'),
    ('PoblacionVacia', 'EmptyPopulation'),
    ('RespuestaInvalida', 'InvalidResponse'),
    ('SinSeccion5A', 'NoSection5A'),
    ('SumarioIlegible', 'UnreadableSummary'),
    ('TaxonomiaInstrumentosVacia', 'EmptyInstrumentTaxonomy'),
    ('TransicionInvalida', 'InvalidTransition'),
    ('VentanaAjena', 'ForeignWindow'),
    ('VentanaMenguada', 'ShrunkWindow'),
    ('VentanaSinDocumentos', 'WindowWithoutDocuments'),
    ('VentanaVacia', 'EmptyWindow'),
    ('VentanaVaciaPorLaFuente', 'SourceEmptiedWindow'),
    ('VolcadoIlegible', 'UnreadableDump');
UPDATE work_queue SET last_error = new || substr(last_error, length(old) + 1)
    FROM renamed_class WHERE substring(last_error FROM '^[A-Za-z0-9]+') = old;
UPDATE daily_counts SET error = new || substr(error, length(old) + 1)
    FROM renamed_class WHERE substring(error FROM '^[A-Za-z0-9]+') = old;
UPDATE daily_counts SET error_action = new || substr(error_action, length(old) + 1)
    FROM renamed_class WHERE substring(error_action FROM '^[A-Za-z0-9]+') = old;
UPDATE boe_observations SET error = new || substr(error, length(old) + 1)
    FROM renamed_class WHERE substring(error FROM '^[A-Za-z0-9]+') = old;
UPDATE run_sources SET hard_stop = new FROM renamed_class WHERE hard_stop = old;

CREATE TEMP TABLE renamed_key_word (old text PRIMARY KEY, new text NOT NULL) ON COMMIT DROP;
INSERT INTO renamed_key_word SELECT old, new FROM renamed_class;
INSERT INTO renamed_key_word VALUES
    ('cuarentena', 'quarantine'),
    ('organo_incoherente', 'inconsistent_buyer'),
    ('convocante_incoherente', 'inconsistent_grantor'),
    ('q_sin_clasificar', 'unclassified_q'),
    ('parada_repetida', 'repeated_stop'),
    ('fallos_en_serie', 'serial_failures'),
    ('sin_proyectar', 'unprojected'),
    ('parada_dura', 'hard_stop'),
    ('paso_fallido', 'failed_step'),
    ('menguada', 'shrunk'),
    ('taxonomias', 'taxonomies'),
    ('copia', 'backup'),
    ('reparacion', 'repair'),
    ('copia_local_parada', 'local_copy_stopped'),
    ('publicacion', 'publish'),
    ('concesiones', 'grants'),
    ('contratos', 'contracts'),
    ('volcado', 'dump'),
    ('copia_local', 'local_copy'),
    ('llenado', 'filling'),
    ('huerfanas', 'orphans'),
    ('reapertura', 'reopening'),
    ('profunda', 'deep'),
    ('proyeccion', 'projection'),
    ('entidades', 'entities'),
    ('convocantes', 'grantors'),
    ('rutas', 'routes'),
    ('organos', 'buyers'),
    ('instrumento_desconocido', 'unknown_instrument'),
    ('campo_obligatorio_ausente', 'missing_required_field'),
    ('tipo_invalido', 'invalid_type'),
    ('fecha_invalida', 'invalid_date'),
    ('valor_fuera_de_rango', 'value_out_of_range'),
    ('xml_ilegible', 'unreadable_xml'),
    ('sin_adjudicatarios', 'no_awardees'),
    ('sin_importe', 'no_amount'),
    ('contrato_incoherente', 'inconsistent_contract');
UPDATE runs SET alerts = ARRAY(
    SELECT (SELECT string_agg(coalesce(w.new, piece), ':' ORDER BY n)
            FROM unnest(string_to_array(alert, ':')) WITH ORDINALITY AS p(piece, n)
            LEFT JOIN renamed_key_word w ON w.old = piece)
    FROM unnest(alerts) WITH ORDINALITY AS a(alert, position) ORDER BY position)
    WHERE alerts <> '{}';

ALTER TABLE work_queue ALTER COLUMN state SET DEFAULT 'pending';
ALTER TABLE entities ALTER COLUMN entity_kind SET DEFAULT 'unclassified';
CREATE INDEX work_queue_claimable_idx ON work_queue (source, available_at)
    WHERE state IN ('pending', 'failed', 'in_progress');

ALTER TABLE work_queue ADD CONSTRAINT work_queue_in_progress_has_claimed_at
    CHECK (((state = 'in_progress') = (claimed_at IS NOT NULL)));
ALTER TABLE work_queue ADD CONSTRAINT work_queue_state_in_closed_set
    CHECK ((state = ANY (ARRAY['pending', 'in_progress', 'done', 'failed', 'dead_letter'])));
ALTER TABLE daily_counts ADD CONSTRAINT daily_counts_action_coherent
    CHECK (
CASE action
    WHEN 'empty' THEN ((error IS NOT NULL) AND (error_action IS NULL))
    WHEN 'failure' THEN ((error IS NOT NULL) OR (error_action IS NOT NULL))
    ELSE ((error IS NULL) AND (error_action IS NULL))
END);
ALTER TABLE daily_counts ADD CONSTRAINT daily_counts_action_valid
    CHECK ((action = ANY (ARRAY['ingested', 'repaginated', 'unchanged', 'empty', 'failure'])));
ALTER TABLE contract_quarantine ADD CONSTRAINT contract_quarantine_invariant_known
    CHECK ((invariant = ANY (ARRAY['unreadable_xml', 'no_awardees', 'no_amount', 'inconsistent_contract'])));
ALTER TABLE runs ADD CONSTRAINT runs_result_in_set
    CHECK ((result = ANY (ARRAY['up_to_date', 'incomplete', 'failed', 'hard_stop', 'refused'])));
ALTER TABLE run_sources ADD CONSTRAINT run_sources_stop_in_set
    CHECK ((stop_reason = ANY (ARRAY['blocked', 'cap', 'consecutive_failures'])));
ALTER TABLE quarantine ADD CONSTRAINT quarantine_invariant_valid
    CHECK ((invariant = ANY (ARRAY['unknown_instrument', 'missing_required_field', 'invalid_type', 'invalid_date', 'value_out_of_range'])));
ALTER TABLE entities ADD CONSTRAINT entities_kind_in_closed_set
    CHECK ((entity_kind = ANY (ARRAY['company', 'nonprofit', 'administration', 'other', 'unclassified'])));
ALTER TABLE l0_documents ADD CONSTRAINT l0_documents_endpoint_known
    CHECK ((endpoint = ANY (ARRAY['summary', 'notice'])));
ALTER TABLE l0_documents ADD CONSTRAINT l0_documents_prefix_matches_endpoint
    CHECK ((((endpoint = 'summary') AND (document_id ~~ 'BOE-S-%')) OR ((endpoint = 'notice') AND (document_id ~~ 'BOE-B-%'))));
ALTER TABLE boe_observations ADD CONSTRAINT boe_observations_outcome_coherent
    CHECK (
CASE outcome
    WHEN 'no_edition' THEN ((summary_id IS NULL) AND (declared IS NULL) AND (stored IS NULL) AND (error IS NULL))
    WHEN 'no_5a' THEN ((summary_id IS NOT NULL) AND (error IS NULL) AND (declared IS NOT NULL) AND (stored IS NOT NULL) AND (declared = 0) AND (stored = 0))
    WHEN 'complete' THEN ((summary_id IS NOT NULL) AND (error IS NULL) AND (declared IS NOT NULL) AND (stored IS NOT NULL) AND (declared > 0) AND (stored = declared))
    WHEN 'incomplete' THEN ((summary_id IS NOT NULL) AND (error IS NULL) AND (declared IS NOT NULL) AND (stored IS NOT NULL) AND (declared > 0) AND (stored < declared))
    WHEN 'failure' THEN (error IS NOT NULL)
    ELSE false
END);
ALTER TABLE boe_observations ADD CONSTRAINT boe_observations_outcome_valid
    CHECK ((outcome = ANY (ARRAY['complete', 'incomplete', 'no_5a', 'no_edition', 'failure'])));
ALTER TABLE publications ADD CONSTRAINT publications_destination_in_set
    CHECK ((destination = ANY (ARRAY['dump', 'local_copy'])));
ALTER TABLE call_routes ADD CONSTRAINT call_routes_class_is_one_of_four
    CHECK ((route_class = ANY (ARRAY['direct_award', 'competitive', 'agreement', 'undetermined'])));
ALTER TABLE contract_quarantine ADD CONSTRAINT contract_quarantine_l0_documents_fk
    FOREIGN KEY (source, endpoint, day_window, document_id, fetched_at) REFERENCES l0_documents(source, endpoint, day_window, document_id, fetched_at);

-- Functions and views.

-- Upper case, no accents, and the usual ways BDNS breaks an Ñ put right. Every search index is built on it.
CREATE FUNCTION normalize_search(text text) RETURNS text
LANGUAGE sql IMMUTABLE STRICT PARALLEL SAFE
AS $$
  SELECT translate(
           upper(
             regexp_replace(
               replace(replace(replace(replace(replace(replace(
                 $1,
                 '&XD1', 'Ñ'),
                 'Ã‘', 'Ñ'),
                 'Ã¿', 'Ñ'),
                 'Ã?', 'Ñ'),
                 'Ã‰', 'É'),
                 'Ð', 'Ñ'),
               '([A-Za-zÀ-ÿ])¿(?=[A-Za-zÀ-ÿ])', '\1Ñ', 'g')
           ),
           'ÁÉÍÓÚÜáéíóúüñ', 'AEIOUUAEIOUUÑ')
$$;

-- One key per awardee: the NIF, or the name when the NIF is missing or masked.
CREATE FUNCTION awardee_key(nif text, name text)
RETURNS text
LANGUAGE sql IMMUTABLE
AS $$
  SELECT CASE WHEN nif IS NULL OR nif LIKE '%*%' THEN name ELSE upper(nif) END
$$;

-- Current grants with their grantor. A NULL level is a level BDNS did not publish.
CREATE VIEW v_grant_rollup AS
SELECT c.id,
       c.grant_code,
       c.grant_date,
       c.registration_date,
       c.beneficiary_nif,
       c.beneficiary_raw,
       c.person_id,
       c.aid_equivalent,
       c.aid_exceeds_face_amount,
       c.instrument,
       c.instrument_raw,
       c.call_id,
       c.call_number,
       c.call_title,
       c.co_official_description,
       c.level1, c.level2, c.level3,
       c.invente_code,
       g.grantor_id,
       c.has_project,
       c.url_br
FROM grants AS c
LEFT JOIN grantor_spellings AS g
       ON c.level1 || E'\x1F' ||
          coalesce(c.level2, E'\x1E') || E'\x1F' ||
          coalesce(c.level3, E'\x1E') = g.spelling_key
WHERE c.valid_to IS NULL;

-- Current contracts, one row per awardee and lot. `represents_lot` marks one row per lot, so a lot's
-- money is added once. `own_amount` is NULL when several awardees share the lot.
CREATE VIEW v_award AS
SELECT a.*,
       count(*) OVER lot AS lot_awardees,
       max(a.award_amount) OVER lot AS lot_amount,
       row_number() OVER (lot ORDER BY awardee_key(a.awardee_nif,
                                                            a.awardee_raw) COLLATE "C") = 1
                                            AS represents_lot,
       bool_and(a.awardee_without_key) OVER lot AS unkeyed_lot,
       CASE WHEN count(*) OVER lot = 1 THEN a.award_amount END AS own_amount
FROM (SELECT k.document_id,
             k.lot,
             k.awardee_raw,
             k.awardee_nif,
             (k.awardee_nif IS NULL
              OR k.awardee_nif LIKE '%*%') AS awardee_without_key,
             k.award_amount,
             k.buyer_nif,
             k.buyer_raw,
             k.buyer_nuts,
             k.department_code,
             k.department_raw,
             o.policy_domain,
             k.procedure_code,
             k.procedure_raw,
             k.contract_type_code,
             k.contract_type_raw
      FROM contracts AS k
      LEFT JOIN buyers AS o ON o.buyer_nif = k.buyer_nif
      WHERE k.valid_to IS NULL) AS a
WINDOW lot AS (PARTITION BY a.document_id, coalesce(a.lot, '-'));

-- The day BOE published each notice.
CREATE VIEW v_published_notice AS
SELECT DISTINCT document_id,
       day_window::date AS day
  FROM l0_documents
 WHERE endpoint = 'notice';

-- The period a transaction asks for, from `boe.period_since` and `boe.period_until`. Without them, everything.
CREATE VIEW v_period AS
SELECT nullif(current_setting('boe.period_since', true), '')::date AS since,
       nullif(current_setting('boe.period_until', true), '')::date AS until,
       CASE WHEN nullif(current_setting('boe.period_since', true), '') IS NULL
             AND nullif(current_setting('boe.period_until', true), '') IS NULL
            THEN '' ELSE ', in the period' END AS period_label;

-- CPV codes of each notice, once per code.
CREATE VIEW v_notice_cpv (document_id, cpv_code, cpv_label) AS
SELECT DISTINCT ON (k.document_id, x.cpv_code)
       k.document_id,
       x.cpv_code,
       substring(k.cpv_raw FROM ('(?n)^' || x.cpv_code || ' (.{0,})$'))
  FROM contracts AS k
  CROSS JOIN LATERAL unnest(k.cpv_codes) AS x(cpv_code)
 WHERE k.valid_to IS NULL
 ORDER BY k.document_id, x.cpv_code,
          substring(k.cpv_raw FROM ('(?n)^' || x.cpv_code || ' (.{0,})$')) COLLATE "C";

-- The latest coherent set of pages of each BDNS window, and whether its pages add up to the declared total.
CREATE VIEW v_l0_snapshot (source, endpoint, day_window, records, discarded_records,
                          last_fetch, adds_up) AS
SELECT source, endpoint, day_window,
       sum(records), sum(discarded_records), max(fetched_at),
       fits
       AND bool_and(total_elements = declared_total)
       AND NOT coalesce(bool_or(is_outdated), false)
       AND sum(records + discarded_records) = declared_total
  FROM (SELECT DISTINCT ON (n.source, n.endpoint, n.day_window, p.page)
               n.source, n.endpoint, n.day_window, n.total_elements AS declared_total,
               n.page * n.page_size < n.total_elements AS fits,
               p.records, p.discarded_records, p.total_elements, p.fetched_at,
               p.fetched_at < n.last_change AS is_outdated
          FROM (SELECT u.source, u.endpoint, u.day_window, u.page_size, u.total_elements, u.page,
                       (SELECT max(o.fetched_at)
                          FROM l0_pages o
                         WHERE o.source = u.source AND o.endpoint = u.endpoint
                           AND o.day_window = u.day_window AND o.total_elements <> u.total_elements) AS last_change
                  FROM (SELECT DISTINCT ON (source, endpoint, day_window)
                               source, endpoint, day_window, page_size, total_elements, page
                          FROM l0_pages
                         ORDER BY source, endpoint, day_window, fetched_at DESC, id DESC) AS u) AS n
          LEFT JOIN l0_pages p
                 ON p.source = n.source AND p.endpoint = n.endpoint AND p.day_window = n.day_window
                AND p.page_size = n.page_size
                AND p.page * p.page_size < n.total_elements
         ORDER BY n.source, n.endpoint, n.day_window, p.page, p.fetched_at DESC, p.id DESC) AS fetches
 GROUP BY source, endpoint, day_window, declared_total, fits;

-- Current grants and euros of each call, with the award route its title gives.
CREATE VIEW v_call_route AS
SELECT c.call_id,
       c.level1,
       count(*) AS grants,
       sum(c.aid_equivalent) AS euros,
       r.route_class,
       r.rule,
       r.version
  FROM v_grant_rollup AS c
  LEFT JOIN call_routes AS r
         ON r.call_id = c.call_id
        AND r.version = 'regex-v1'
 GROUP BY c.call_id, c.level1, r.route_class, r.rule, r.version;

CREATE VIEW v_metric_buyer_concentration AS
SELECT 'contracts'::text AS ledger,
       buyer_nif,
       sum(contracts)::bigint AS contracts,
       count(*) FILTER (WHERE NOT without_key) AS awardees,
       lots_euros AS euros,
       unkeyed_lots_euros AS unkeyed_euros,
       max(euros) FILTER (WHERE NOT without_key) AS top1_euros,
       round(sum((euros / nullif(with_key, 0)) ^ 2)
             FILTER (WHERE NOT without_key) * 10000, 2) AS hhi,
       shared_lots_euros AS shared_euros
FROM (SELECT b.*,
             sum(CASE WHEN without_key THEN 0 ELSE euros END)
               OVER (PARTITION BY buyer_nif) AS with_key
        FROM (SELECT buyer_nif,
                     awardee_without_key AS without_key,
                     CASE WHEN awardee_without_key THEN NULL
                          ELSE upper(awardee_nif) END AS nif,
                     count(*) AS contracts,
                     coalesce(sum(own_amount), 0) AS euros
                FROM v_award
               WHERE buyer_nif IS NOT NULL
                 AND ((SELECT since IS NULL AND until IS NULL FROM v_period)
                      OR document_id IN (SELECT document_id FROM v_published_notice
                                           WHERE day >= coalesce((SELECT since FROM v_period), '-infinity'::date)
                                             AND day < coalesce((SELECT until FROM v_period), 'infinity'::date)))
               GROUP BY 1, 2, 3) AS b) AS c
JOIN (SELECT buyer_nif,
             sum(lot_amount) FILTER (WHERE represents_lot) AS lots_euros,
             coalesce(sum(lot_amount) FILTER (WHERE represents_lot
                                                  AND unkeyed_lot), 0) AS unkeyed_lots_euros,
             coalesce(sum(lot_amount) FILTER (WHERE represents_lot
                                                  AND lot_awardees > 1
                                                  AND NOT unkeyed_lot), 0) AS shared_lots_euros
        FROM v_award
       WHERE buyer_nif IS NOT NULL
         AND ((SELECT since IS NULL AND until IS NULL FROM v_period)
              OR document_id IN (SELECT document_id FROM v_published_notice
                                   WHERE day >= coalesce((SELECT since FROM v_period), '-infinity'::date)
                                     AND day < coalesce((SELECT until FROM v_period), 'infinity'::date)))
       GROUP BY buyer_nif) AS l USING (buyer_nif)
GROUP BY buyer_nif, lots_euros, unkeyed_lots_euros, shared_lots_euros;

CREATE VIEW v_metric_procedure AS
SELECT 'contracts'::text AS ledger,
       procedure_code,
       string_agg(DISTINCT procedure_raw, ' | ' ORDER BY procedure_raw)
                                                          AS procedures_raw,
       count(DISTINCT document_id) AS notices,
       count(*) FILTER (WHERE represents_lot) AS lots,
       sum(lot_amount) FILTER (WHERE represents_lot) AS euros,
       coalesce(sum(lot_amount) FILTER (WHERE represents_lot AND unkeyed_lot), 0)
                                                          AS unkeyed_euros
  FROM v_award
 WHERE (SELECT since IS NULL AND until IS NULL FROM v_period)
    OR document_id IN (SELECT document_id FROM v_published_notice
                         WHERE day >= coalesce((SELECT since FROM v_period), '-infinity'::date)
                           AND day < coalesce((SELECT until FROM v_period), 'infinity'::date))
 GROUP BY procedure_code;

CREATE VIEW v_metric_buyer_concentration_top3 AS
SELECT 'contracts'::text AS ledger,
       l.buyer_nif,
       coalesce(k.awardees, 0) AS awardees,
       l.euros,
       k.top3_euros
FROM (SELECT buyer_nif,
             sum(lot_amount) FILTER (WHERE represents_lot) AS euros
        FROM v_award
       WHERE buyer_nif IS NOT NULL
         AND ((SELECT since IS NULL AND until IS NULL FROM v_period)
              OR document_id IN (SELECT document_id FROM v_published_notice
                                   WHERE day >= coalesce((SELECT since FROM v_period), '-infinity'::date)
                                     AND day < coalesce((SELECT until FROM v_period), 'infinity'::date)))
       GROUP BY buyer_nif) AS l
LEFT JOIN (SELECT buyer_nif,
                  count(*) AS awardees,
                  sum(euros) FILTER (WHERE place <= 3) AS top3_euros
             FROM (SELECT buyer_nif,
                          euros,
                          row_number() OVER (PARTITION BY buyer_nif
                                             ORDER BY euros DESC, nif COLLATE "C") AS place
                     FROM (SELECT buyer_nif,
                                  upper(awardee_nif) AS nif,
                                  coalesce(sum(own_amount), 0) AS euros
                             FROM v_award
                            WHERE NOT awardee_without_key
                              AND ((SELECT since IS NULL AND until IS NULL FROM v_period)
                                   OR document_id IN (SELECT document_id FROM v_published_notice
                                                        WHERE day >= coalesce((SELECT since FROM v_period), '-infinity'::date)
                                                          AND day < coalesce((SELECT until FROM v_period), 'infinity'::date)))
                            GROUP BY buyer_nif, upper(awardee_nif)) AS a) AS b
            GROUP BY buyer_nif) AS k
  ON k.buyer_nif = l.buyer_nif;

CREATE VIEW v_metric_awardee_dependency AS
SELECT 'contracts'::text AS ledger,
       nif,
       sum(contracts)::bigint AS contracts,
       count(*) AS buyers,
       sum(euros) AS euros,
       max(euros) AS main_buyer_euros,
       CASE WHEN max(euros) > 0
            THEN (array_agg(buyer_nif ORDER BY euros DESC, buyer_nif COLLATE "C"))[1]
       END AS main_buyer,
       sum(shared_euros) AS shared_euros
FROM (SELECT upper(awardee_nif) AS nif,
             buyer_nif,
             count(*) AS contracts,
             coalesce(sum(own_amount), 0) AS euros,
             coalesce(sum(lot_amount) FILTER (WHERE lot_awardees > 1), 0)
                                              AS shared_euros
        FROM v_award
       WHERE buyer_nif IS NOT NULL
         AND NOT awardee_without_key
         AND ((SELECT since IS NULL AND until IS NULL FROM v_period)
              OR document_id IN (SELECT document_id FROM v_published_notice
                                   WHERE day >= coalesce((SELECT since FROM v_period), '-infinity'::date)
                                     AND day < coalesce((SELECT until FROM v_period), 'infinity'::date)))
       GROUP BY upper(awardee_nif), buyer_nif) AS r
GROUP BY nif;

CREATE VIEW v_metric_buyer_awardee_pairs AS
SELECT 'contracts'::text AS ledger,
       r.buyer_nif,
       r.nif,
       r.contracts,
       r.notices,
       m.distinct_months,
       r.euros,
       r.shared_euros
FROM (SELECT buyer_nif,
             upper(awardee_nif) AS nif,
             count(*) AS contracts,
             count(DISTINCT document_id) AS notices,
             coalesce(sum(own_amount), 0) AS euros,
             coalesce(sum(lot_amount) FILTER (WHERE lot_awardees > 1), 0)
                                              AS shared_euros
        FROM v_award
       WHERE buyer_nif IS NOT NULL
         AND NOT awardee_without_key
         AND ((SELECT since IS NULL AND until IS NULL FROM v_period)
              OR document_id IN (SELECT document_id FROM v_published_notice
                                   WHERE day >= coalesce((SELECT since FROM v_period), '-infinity'::date)
                                     AND day < coalesce((SELECT until FROM v_period), 'infinity'::date)))
       GROUP BY buyer_nif, upper(awardee_nif)) AS r
LEFT JOIN (SELECT d.buyer_nif,
                  d.nif,
                  count(DISTINCT date_trunc('month', f.day)) AS distinct_months
             FROM (SELECT DISTINCT buyer_nif,
                                   upper(awardee_nif) AS nif,
                                   document_id
                     FROM v_award) AS d
             JOIN v_published_notice AS f ON f.document_id = d.document_id
            WHERE f.day >= coalesce((SELECT since FROM v_period), '-infinity'::date)
              AND f.day < coalesce((SELECT until FROM v_period), 'infinity'::date)
            GROUP BY d.buyer_nif, d.nif) AS m
  ON m.buyer_nif = r.buyer_nif AND m.nif = r.nif;

-- Awards with the SME mark BOE publishes.
CREATE VIEW v_sme_award AS
SELECT a.*, k.is_sme
  FROM v_award AS a
  JOIN contracts AS k
    ON k.valid_to IS NULL
   AND k.document_id = a.document_id
   AND coalesce(k.lot, '-') = coalesce(a.lot, '-')
   AND awardee_key(k.awardee_nif, k.awardee_raw)
       = awardee_key(a.awardee_nif, a.awardee_raw);

CREATE VIEW v_metric_cpv AS
SELECT 'contracts'::text AS ledger,
       c.cpv_code,
       string_agg(DISTINCT c.cpv_label, ' | ' ORDER BY c.cpv_label) AS cpv_labels,
       count(DISTINCT a.document_id) AS notices,
       count(*) FILTER (WHERE a.represents_lot) AS lots,
       sum(a.lot_amount) FILTER (WHERE a.represents_lot) AS euros
  FROM v_award AS a
  LEFT JOIN v_notice_cpv AS c ON c.document_id = a.document_id
 WHERE (SELECT since IS NULL AND until IS NULL FROM v_period)
    OR a.document_id IN (SELECT document_id FROM v_published_notice
                           WHERE day >= coalesce((SELECT since FROM v_period), '-infinity'::date)
                             AND day < coalesce((SELECT until FROM v_period), 'infinity'::date))
 GROUP BY c.cpv_code;

CREATE VIEW v_metric_composition AS
SELECT 'grants'::text AS ledger,
       'entity_kind'::text AS axis,
       coalesce(e.entity_kind, '(null)') AS value,
       count(*) AS rows,
       sum(r.aid_equivalent) AS euros
  FROM v_grant_rollup AS r
  JOIN entities AS e ON e.nif = r.beneficiary_nif
 WHERE ((SELECT since FROM v_period) IS NULL
        OR r.grant_date >= (SELECT since FROM v_period))
   AND ((SELECT until FROM v_period) IS NULL
        OR r.grant_date < (SELECT until FROM v_period))
 GROUP BY 3
UNION ALL
SELECT 'grants', 'level1', coalesce(level1, '(null)'),
       count(*), sum(aid_equivalent)
  FROM v_grant_rollup
 WHERE ((SELECT since FROM v_period) IS NULL
        OR grant_date >= (SELECT since FROM v_period))
   AND ((SELECT until FROM v_period) IS NULL
        OR grant_date < (SELECT until FROM v_period))
 GROUP BY 3
UNION ALL
SELECT 'grants', 'instrument', coalesce(instrument::text, '(null)'),
       count(*), sum(aid_equivalent)
  FROM v_grant_rollup
 WHERE ((SELECT since FROM v_period) IS NULL
        OR grant_date >= (SELECT since FROM v_period))
   AND ((SELECT until FROM v_period) IS NULL
        OR grant_date < (SELECT until FROM v_period))
 GROUP BY 3
UNION ALL
SELECT 'contracts', 'policy_domain', policy_domain::text,
       count(*), sum(lot_amount) FILTER (WHERE represents_lot)
  FROM v_award
 WHERE policy_domain IS NOT NULL
   AND ((SELECT since IS NULL AND until IS NULL FROM v_period)
        OR document_id IN (SELECT document_id FROM v_published_notice
                             WHERE day >= coalesce((SELECT since FROM v_period), '-infinity'::date)
                               AND day < coalesce((SELECT until FROM v_period), 'infinity'::date)))
 GROUP BY 3;

CREATE VIEW v_metric_month_end AS
SELECT 'grants'::text AS ledger,
       to_char(start, 'YYYY-MM') AS month,
       count(*) AS grants,
       sum(aid_equivalent) AS euros,
       coalesce(sum(aid_equivalent) FILTER (WHERE grant_date = last_day), 0)
                                  AS last_day_euros,
       coalesce(sum(aid_equivalent) FILTER (WHERE grant_date > last_day - 3), 0)
                                  AS last_3_days_euros
FROM (SELECT grant_date,
             aid_equivalent,
             date_trunc('month', grant_date)::date AS start,
             (date_trunc('month', grant_date)
              + interval '1 month - 1 day')::date AS last_day
        FROM v_grant_rollup
       WHERE ((SELECT since FROM v_period) IS NULL
              OR grant_date >= (SELECT since FROM v_period))
         AND ((SELECT until FROM v_period) IS NULL
              OR grant_date < (SELECT until FROM v_period))) AS r
GROUP BY start, last_day;

CREATE VIEW v_metric_route AS
SELECT 'grants'::text AS ledger,
       version,
       level1,
       count(*) AS calls,
       sum(euros) AS euros,
       count(*) FILTER (WHERE route_class = 'direct_award') AS direct_award_calls,
       coalesce(sum(euros) FILTER (WHERE route_class = 'direct_award'), 0) AS direct_award_euros,
       count(*) FILTER (WHERE route_class = 'direct_award' AND rule = 'R5') AS r5_calls,
       coalesce(sum(euros) FILTER (WHERE route_class = 'direct_award' AND rule = 'R5'), 0) AS r5_euros,
       count(*) FILTER (WHERE route_class = 'direct_award' AND rule = 'R6') AS r6_calls,
       coalesce(sum(euros) FILTER (WHERE route_class = 'direct_award' AND rule = 'R6'), 0) AS r6_euros,
       count(*) FILTER (WHERE route_class = 'competitive') AS competitive_calls,
       coalesce(sum(euros) FILTER (WHERE route_class = 'competitive'), 0) AS competitive_euros,
       count(*) FILTER (WHERE route_class = 'agreement') AS agreement_calls,
       coalesce(sum(euros) FILTER (WHERE route_class = 'agreement'), 0) AS agreement_euros,
       count(*) FILTER (WHERE route_class = 'undetermined') AS undetermined_calls,
       coalesce(sum(euros) FILTER (WHERE route_class = 'undetermined'), 0) AS undetermined_euros
  FROM (SELECT c.call_id,
               c.level1,
               sum(c.aid_equivalent) AS euros,
               r.route_class,
               r.rule,
               r.version
          FROM v_grant_rollup AS c
          JOIN (SELECT call_id, route_class, rule, version
                  FROM call_routes
                 WHERE version = 'regex-v1') AS r
            ON r.call_id = c.call_id
         WHERE ((SELECT since FROM v_period) IS NULL
                OR c.grant_date >= (SELECT since FROM v_period))
           AND ((SELECT until FROM v_period) IS NULL
                OR c.grant_date < (SELECT until FROM v_period))
         GROUP BY c.call_id, c.level1, r.route_class, r.rule, r.version) AS v
 WHERE route_class IS NOT NULL
 GROUP BY version, level1;

-- Windows read to the end, per month. A window whose snapshot does not add up does not count.
CREATE VIEW v_swept_windows (month, swept_windows, days_in_month,
                                            horizon_days) AS
WITH day_windows AS (
  SELECT day_window::date AS day,
         (last_fetch AT TIME ZONE 'UTC')::date AS last_fetch
    FROM v_l0_snapshot
   WHERE source = 'bdns' AND endpoint = 'concesiones/busqueda'
     AND adds_up
     AND (last_fetch AT TIME ZONE 'UTC')::date >= day_window::date
),
sweeps AS (
  SELECT to_char(day, 'YYYY-MM') AS month,
         count(*) AS swept_windows,
         min(last_fetch - day) AS horizon_days
    FROM day_windows
   GROUP BY 1
)
SELECT month, swept_windows,
       (to_date(month, 'YYYY-MM') + interval '1 month')::date - to_date(month, 'YYYY-MM'),
       horizon_days
  FROM sweeps;

-- Each current grant with one key per recipient. A grant without a NIF takes the NIF its BDNS person id has
-- elsewhere, and only without any does the person id become the key.
CREATE VIEW v_grant_key AS
SELECT c.*,
       coalesce('nif:' || c.entity_nif, 'idp:' || c.person_id::text) AS key
  FROM (SELECT r.*,
               coalesce(r.beneficiary_nif,
                        (SELECT jsonb_object_agg(m.person_id::text, m.nif)
                           FROM (SELECT d.person_id,
                                        coalesce((SELECT min(o.beneficiary_nif COLLATE "C")
                                                    FROM grants o
                                                   WHERE o.person_id = d.person_id
                                                     AND o.valid_to IS NULL
                                                     AND o.beneficiary_nif IS NOT NULL),
                                                 (SELECT e.nif
                                                    FROM entities e
                                                   WHERE e.person_id = d.person_id
                                                     AND e.nif IS NOT NULL)) AS nif
                                   FROM (SELECT DISTINCT person_id
                                           FROM grants
                                          WHERE valid_to IS NULL AND beneficiary_nif IS NULL) AS d) AS m)
                        ->> r.person_id::text) AS entity_nif
          FROM v_grant_rollup r) AS c;

-- Days from the award of a grant to its publication, per award month. Recent months are incomplete,
-- because their late grants have not arrived: `p90_censored` says so.
CREATE VIEW v_publication_delay (month, grants, min_delay, delay_p50,
                                   delay_p90, max_delay, swept_windows,
                                   days_in_month, horizon_days, p90_censored) AS
WITH months AS (
  SELECT to_char(grant_date, 'YYYY-MM') AS month,
         count(*) AS grants,
         min(publication_delay) AS min_delay,
         percentile_disc(0.5) WITHIN GROUP (ORDER BY publication_delay) AS delay_p50,
         percentile_disc(0.9) WITHIN GROUP (ORDER BY publication_delay) AS delay_p90,
         max(publication_delay) AS max_delay
    FROM grants
   WHERE valid_to IS NULL
   GROUP BY 1
)
SELECT m.month, m.grants, m.min_delay, m.delay_p50, m.delay_p90, m.max_delay,
       coalesce(v.swept_windows, 0),
       (to_date(m.month, 'YYYY-MM') + interval '1 month')::date - to_date(m.month, 'YYYY-MM'),
       v.horizon_days,
       m.delay_p90 >= v.horizon_days
  FROM months m
  LEFT JOIN v_swept_windows v ON v.month = m.month;

-- The same delay per grantor.
CREATE VIEW v_grantor_delay (month, grantor_id, grants, min_delay,
                                  delay_p50, delay_p90, max_delay,
                                  horizon_days, p90_censored) AS
WITH groups AS (
  SELECT to_char(r.grant_date, 'YYYY-MM') AS month,
         r.grantor_id,
         count(*) AS grants,
         min(c.publication_delay) AS min_delay,
         percentile_disc(0.5) WITHIN GROUP (ORDER BY c.publication_delay) AS delay_p50,
         percentile_disc(0.9) WITHIN GROUP (ORDER BY c.publication_delay) AS delay_p90,
         max(c.publication_delay) AS max_delay
    FROM v_grant_rollup r
    JOIN grants c ON c.id = r.id AND c.valid_to IS NULL
   WHERE r.grantor_id IS NOT NULL
   GROUP BY 1, 2
)
SELECT g.month, g.grantor_id, g.grants, g.min_delay, g.delay_p50,
       g.delay_p90, g.max_delay,
       v.horizon_days,
       g.delay_p90 >= v.horizon_days
  FROM groups g
  LEFT JOIN v_swept_windows v ON v.month = g.month;

-- Two more coverage figures: lots without a readable CPV and awardees without an SME mark. The chat does not read them.
CREATE VIEW v_coverage_pages (ledger, figure, day_window, numerator, denominator, population) AS
SELECT 'contracts'::text, 'lot without a readable CPV'::text, NULL::text,
       count(*) FILTER (WHERE a.represents_lot AND c.document_id IS NULL)::numeric,
       count(*) FILTER (WHERE a.represents_lot)::numeric,
       'current lots' || (SELECT period_label FROM v_period)
  FROM v_award AS a
  LEFT JOIN (SELECT DISTINCT document_id FROM v_notice_cpv) AS c
    ON c.document_id = a.document_id
 WHERE (SELECT since IS NULL AND until IS NULL FROM v_period)
    OR a.document_id IN (SELECT document_id FROM v_published_notice
                           WHERE day >= coalesce((SELECT since FROM v_period), '-infinity'::date)
                             AND day < coalesce((SELECT until FROM v_period), 'infinity'::date))
UNION ALL
SELECT 'contracts', 'awardee without an SME mark', NULL,
       count(*) FILTER (WHERE is_sme IS NULL)::numeric,
       count(*)::numeric,
       'current contracts' || (SELECT period_label FROM v_period)
  FROM v_sme_award
 WHERE (SELECT since IS NULL AND until IS NULL FROM v_period)
    OR document_id IN (SELECT document_id FROM v_published_notice
                         WHERE day >= coalesce((SELECT since FROM v_period), '-infinity'::date)
                           AND day < coalesce((SELECT until FROM v_period), 'infinity'::date));

CREATE VIEW v_metric_sme AS
SELECT 'contracts'::text AS ledger,
       buyer_nif,
       sum(awards)::bigint AS contracts,
       sum(sme_awards)::bigint AS sme_contracts,
       count(*) AS lots,
       count(*) FILTER (WHERE sme_awards = awards) AS sme_lots,
       sum(euros) AS euros,
       coalesce(sum(euros) FILTER (WHERE sme_awards = awards), 0)
                                                                    AS sme_lots_euros,
       coalesce(sum(euros) FILTER (WHERE sme_awards > 0
                                     AND sme_awards < awards), 0)
                                                                    AS mixed_lots_euros
  FROM (SELECT buyer_nif,
               document_id,
               coalesce(lot, '-') AS lot,
               count(*) AS awards,
               count(*) FILTER (WHERE is_sme) AS sme_awards,
               sum(lot_amount) FILTER (WHERE represents_lot) AS euros
          FROM v_sme_award
         WHERE buyer_nif IS NOT NULL
           AND ((SELECT since IS NULL AND until IS NULL FROM v_period)
                OR document_id IN (SELECT document_id FROM v_published_notice
                                     WHERE day >= coalesce((SELECT since FROM v_period), '-infinity'::date)
                                       AND day < coalesce((SELECT until FROM v_period), 'infinity'::date)))
         GROUP BY buyer_nif, document_id, coalesce(lot, '-')) AS l
 GROUP BY buyer_nif;

-- What every figure leaves out: a numerator, its denominator and what the denominator counts.
CREATE VIEW v_coverage (ledger, figure, day_window, numerator, denominator, population) AS
WITH current_rows AS MATERIALIZED (
  SELECT count(*) AS current_rows,
         count(*) FILTER (WHERE c.beneficiary_nif IS NULL) AS without_nif,
         coalesce(sum(c.aid_equivalent), 0) AS euros,
         coalesce(sum(c.aid_equivalent) FILTER (WHERE c.beneficiary_nif IS NULL), 0) AS euros_without_nif,
         count(*) FILTER (WHERE c.aid_exceeds_face_amount) AS flag,
         count(*) FILTER (WHERE c.publication_delay < 0) AS negative_delay,
         coalesce(sum(c.aid_equivalent) FILTER (WHERE e.nif IS NOT NULL), 0) AS euros_with_row,
         coalesce(sum(c.aid_equivalent) FILTER (WHERE e.entity_kind = 'unclassified'), 0) AS untyped_euros,
         count(*) FILTER (WHERE c.beneficiary_nif IS NOT NULL) AS with_nif,
         count(*) FILTER (WHERE c.beneficiary_nif IS NOT NULL AND e.nif IS NULL) AS without_row
    FROM grants c
    LEFT JOIN entities e ON e.nif = c.beneficiary_nif
   WHERE c.valid_to IS NULL
     AND ((SELECT since IS NULL AND until IS NULL FROM v_period)
          OR (c.grant_date >= coalesce((SELECT since FROM v_period), '-infinity'::date)
          AND c.grant_date < coalesce((SELECT until FROM v_period), 'infinity'::date)))
), withdrawn AS MATERIALIZED (
  SELECT count(*) FILTER (WHERE NOT current) AS withdrawn,
         count(*) AS seen,
         coalesce(sum(aid_equivalent) FILTER (WHERE NOT current), 0) AS withdrawn_euros,
         coalesce(sum(aid_equivalent), 0) AS euros
    FROM (SELECT DISTINCT ON (grant_code) aid_equivalent, grant_date,
                 bool_or(valid_to IS NULL) OVER (PARTITION BY grant_code) AS current
            FROM grants ORDER BY grant_code, valid_from DESC, version_id DESC) AS u
   WHERE grant_date >= coalesce((SELECT since FROM v_period), '-infinity'::date)
     AND grant_date < coalesce((SELECT until FROM v_period), 'infinity'::date)
), routes AS MATERIALIZED (
  SELECT count(*) FILTER (WHERE route_class IS NULL) AS unrouted,
         count(*) AS calls,
         coalesce(sum(euros) FILTER (WHERE route_class IS NULL), 0) AS unrouted_euros,
         coalesce(sum(euros), 0) AS euros
    FROM (SELECT route_class, euros
            FROM v_call_route
           WHERE (SELECT since IS NULL AND until IS NULL FROM v_period)
          UNION ALL
          SELECT r.route_class, g.euros
            FROM (SELECT call_id, level1, sum(aid_equivalent) AS euros
                    FROM v_grant_rollup
                   WHERE grant_date >= coalesce((SELECT since FROM v_period), '-infinity'::date)
                     AND grant_date < coalesce((SELECT until FROM v_period), 'infinity'::date)
                   GROUP BY call_id, level1) AS g
            LEFT JOIN (SELECT DISTINCT call_id, route_class FROM v_call_route) AS r
                   ON r.call_id = g.call_id
           WHERE NOT (SELECT since IS NULL AND until IS NULL FROM v_period)) AS v
), l0_snapshot AS MATERIALIZED (
  SELECT day_window, records, discarded_records, adds_up
    FROM v_l0_snapshot
)
SELECT 'grants', 'quarantine', NULL::text,
       (SELECT count(*)
          FROM (SELECT DISTINCT day_window,
                       coalesce('id:' || origin_id, 'l0:' || page_size || '/' || page
                                || '/' || fetched_at || '/' || position)
                  FROM quarantine
                 WHERE resolved_at IS NULL
                   AND ((SELECT since FROM v_period) IS NULL
                        OR day_window >= to_char((SELECT since FROM v_period), 'YYYY-MM-DD') COLLATE "C")
                   AND ((SELECT until FROM v_period) IS NULL
                        OR day_window < to_char((SELECT until FROM v_period), 'YYYY-MM-DD') COLLATE "C")
               ) AS still_open)::numeric,
       ((SELECT count(*)
           FROM grants
          WHERE valid_to IS NULL
            AND grant_date >= coalesce((SELECT since FROM v_period), '-infinity'::date)
            AND grant_date < coalesce((SELECT until FROM v_period), 'infinity'::date))
        + (SELECT count(*)
             FROM (SELECT DISTINCT day_window,
                          coalesce('id:' || origin_id, 'l0:' || page_size || '/' || page
                                   || '/' || fetched_at || '/' || position)
                     FROM quarantine
                    WHERE resolved_at IS NULL
                      AND ((SELECT since FROM v_period) IS NULL
                           OR day_window >= to_char((SELECT since FROM v_period), 'YYYY-MM-DD') COLLATE "C")
                      AND ((SELECT until FROM v_period) IS NULL
                           OR day_window < to_char((SELECT until FROM v_period), 'YYYY-MM-DD') COLLATE "C")
                  ) AS still_open)
        - (SELECT count(*)
             FROM (SELECT DISTINCT q.day_window, q.origin_id
                     FROM quarantine q
                    WHERE q.resolved_at IS NULL
                      AND ((SELECT since FROM v_period) IS NULL
                           OR q.day_window >= to_char((SELECT since FROM v_period), 'YYYY-MM-DD') COLLATE "C")
                      AND ((SELECT until FROM v_period) IS NULL
                           OR q.day_window < to_char((SELECT until FROM v_period), 'YYYY-MM-DD') COLLATE "C")
                      AND EXISTS (SELECT 1 FROM grants c
                                   WHERE c.id = q.origin_id AND c.valid_to IS NULL
                                     AND to_char(c.grant_date, 'YYYY-MM-DD') = q.day_window
                                     AND c.grant_date >= coalesce((SELECT since FROM v_period), '-infinity'::date)
                                     AND c.grant_date < coalesce((SELECT until FROM v_period), 'infinity'::date))
                  ) AS in_both))::numeric,
       'BDNS records attempted (with a current grant or an open quarantine, each counted once)'
       || (SELECT period_label FROM v_period)
UNION ALL
SELECT 'grants', 'quarantine with a current grant', NULL,
       (SELECT count(*)
          FROM (SELECT DISTINCT q.day_window,
                       coalesce('id:' || q.origin_id, 'l0:' || q.page_size || '/' || q.page
                                || '/' || q.fetched_at || '/' || q.position)
                  FROM quarantine q
                 WHERE q.resolved_at IS NULL
                   AND EXISTS (SELECT 1 FROM grants c
                                WHERE c.id = q.origin_id AND c.valid_to IS NULL)
                   AND ((SELECT since FROM v_period) IS NULL
                        OR q.day_window >= to_char((SELECT since FROM v_period), 'YYYY-MM-DD') COLLATE "C")
                   AND ((SELECT until FROM v_period) IS NULL
                        OR q.day_window < to_char((SELECT until FROM v_period), 'YYYY-MM-DD') COLLATE "C")
               ) AS with_current)::numeric,
       (SELECT count(*)
          FROM (SELECT DISTINCT day_window,
                       coalesce('id:' || origin_id, 'l0:' || page_size || '/' || page
                                || '/' || fetched_at || '/' || position)
                  FROM quarantine
                 WHERE resolved_at IS NULL
                   AND ((SELECT since FROM v_period) IS NULL
                        OR day_window >= to_char((SELECT since FROM v_period), 'YYYY-MM-DD') COLLATE "C")
                   AND ((SELECT until FROM v_period) IS NULL
                        OR day_window < to_char((SELECT until FROM v_period), 'YYYY-MM-DD') COLLATE "C")
               ) AS still_open)::numeric,
       'BDNS records in open quarantine (with a current grant: an earlier version of the record still in L1)'
       || (SELECT period_label FROM v_period)
UNION ALL
SELECT 'grants', 'unattributed grants', NULL,
       (SELECT without_nif FROM current_rows)::numeric, (SELECT current_rows FROM current_rows)::numeric,
       'current grants' || (SELECT period_label FROM v_period)
UNION ALL
SELECT 'grants', 'unattributed money', NULL,
       (SELECT euros_without_nif FROM current_rows)::numeric, (SELECT euros FROM current_rows)::numeric,
       'current aid_equivalent euros' || (SELECT period_label FROM v_period)
UNION ALL
SELECT 'grants', 'aid above face amount', NULL,
       (SELECT flag FROM current_rows)::numeric, (SELECT current_rows FROM current_rows)::numeric,
       'current grants' || (SELECT period_label FROM v_period)
UNION ALL
SELECT 'grants', 'L0 discards', NULL,
       coalesce(sum(discarded_records), 0)::numeric,
       coalesce(sum(records + discarded_records), 0)::numeric,
       'records received from BDNS' || (SELECT period_label FROM v_period)
  FROM l0_snapshot
 WHERE ((SELECT since FROM v_period) IS NULL
        OR day_window >= to_char((SELECT since FROM v_period), 'YYYY-MM-DD') COLLATE "C")
   AND ((SELECT until FROM v_period) IS NULL
        OR day_window < to_char((SELECT until FROM v_period), 'YYYY-MM-DD') COLLATE "C")
UNION ALL
SELECT 'grants', 'L0 discards', day_window,
       sum(discarded_records)::numeric,
       sum(records + discarded_records)::numeric,
       'records received from BDNS in the window'
  FROM l0_snapshot
 WHERE records IS NOT NULL
   AND ((SELECT since FROM v_period) IS NULL
        OR day_window >= to_char((SELECT since FROM v_period), 'YYYY-MM-DD') COLLATE "C")
   AND ((SELECT until FROM v_period) IS NULL
        OR day_window < to_char((SELECT until FROM v_period), 'YYYY-MM-DD') COLLATE "C")
 GROUP BY day_window
UNION ALL
SELECT 'grants', 'L0 windows not reflected in L1', NULL,
       count(*) FILTER (WHERE NOT in_l0.adds_up OR in_l0.records <> coalesce(in_l1.records, 0))::numeric,
       count(*)::numeric,
       'BDNS windows with pages in L0 (compares how many records the current snapshot has with how many L1 has, current grant or open quarantine: two errors that cancel out stay unseen, and a window whose snapshot does not add up counts as unreflected)'
       || (SELECT period_label FROM v_period)
  FROM (SELECT day_window, bool_and(adds_up) AS adds_up, sum(records) AS records
          FROM l0_snapshot
         GROUP BY day_window) AS in_l0
  LEFT JOIN (SELECT day_window, sum(records) AS records
               FROM (SELECT to_char(grant_date, 'YYYY-MM-DD') AS day_window, count(*) AS records
                       FROM grants WHERE valid_to IS NULL
                      GROUP BY grant_date
                     UNION ALL
                     SELECT day_window, count(*)
                       FROM (SELECT DISTINCT day_window,
                                    coalesce('id:' || origin_id, 'l0:' || page_size || '/' || page
                                     || '/' || fetched_at || '/' || position)
                               FROM quarantine WHERE resolved_at IS NULL) AS still_open
                      GROUP BY day_window
                     UNION ALL
                     SELECT day_window, -count(*)
                       FROM (SELECT DISTINCT q.day_window, q.origin_id
                               FROM quarantine q
                              WHERE q.resolved_at IS NULL
                                AND EXISTS (SELECT 1 FROM grants c
                                             WHERE c.id = q.origin_id AND c.valid_to IS NULL
                                               AND to_char(c.grant_date, 'YYYY-MM-DD') = q.day_window)
                            ) AS in_both
                      GROUP BY day_window) AS fragments
              GROUP BY day_window) AS in_l1
       USING (day_window)
 WHERE ((SELECT since FROM v_period) IS NULL
        OR day_window >= to_char((SELECT since FROM v_period), 'YYYY-MM-DD') COLLATE "C")
   AND ((SELECT until FROM v_period) IS NULL
        OR day_window < to_char((SELECT until FROM v_period), 'YYYY-MM-DD') COLLATE "C")
UNION ALL
SELECT 'contracts', 'quarantine', NULL,
       (SELECT count(DISTINCT document_id)
          FROM contract_quarantine
         WHERE resolved_at IS NULL
           AND ((SELECT since IS NULL AND until IS NULL FROM v_period)
                OR document_id IN (SELECT document_id FROM v_published_notice
                                     WHERE day >= coalesce((SELECT since FROM v_period), '-infinity'::date)
                                       AND day < coalesce((SELECT until FROM v_period), 'infinity'::date))))::numeric,
       (SELECT count(DISTINCT document_id)
          FROM (SELECT document_id FROM contracts WHERE valid_to IS NULL
                UNION
                SELECT document_id FROM contract_quarantine WHERE resolved_at IS NULL) AS attempted
         WHERE (SELECT since IS NULL AND until IS NULL FROM v_period)
            OR document_id IN (SELECT document_id FROM v_published_notice
                                 WHERE day >= coalesce((SELECT since FROM v_period), '-infinity'::date)
                                   AND day < coalesce((SELECT until FROM v_period), 'infinity'::date)))::numeric,
       'BOE notices attempted (with a current contract or an open quarantine, each counted once)'
       || (SELECT period_label FROM v_period)
UNION ALL
SELECT 'contracts', 'quarantine with a current contract', NULL,
       (SELECT count(DISTINCT q.document_id)
          FROM contract_quarantine q
         WHERE q.resolved_at IS NULL
           AND EXISTS (SELECT 1 FROM contracts c
                        WHERE c.document_id = q.document_id AND c.valid_to IS NULL)
           AND ((SELECT since IS NULL AND until IS NULL FROM v_period)
                OR q.document_id IN (SELECT document_id FROM v_published_notice
                                       WHERE day >= coalesce((SELECT since FROM v_period), '-infinity'::date)
                                         AND day < coalesce((SELECT until FROM v_period), 'infinity'::date))))::numeric,
       (SELECT count(DISTINCT document_id)
          FROM contract_quarantine
         WHERE resolved_at IS NULL
           AND ((SELECT since IS NULL AND until IS NULL FROM v_period)
                OR document_id IN (SELECT document_id FROM v_published_notice
                                     WHERE day >= coalesce((SELECT since FROM v_period), '-infinity'::date)
                                       AND day < coalesce((SELECT until FROM v_period), 'infinity'::date))))::numeric,
       'notices in open quarantine (with a current contract: lots written in this or another pass, or earlier versions still current)'
       || (SELECT period_label FROM v_period)
UNION ALL
SELECT 'contracts', 'L0 formalizations with neither contract nor quarantine', NULL,
       count(*) FILTER (WHERE NOT in_l1)::numeric,
       count(*)::numeric,
       'BOE notices in L0 whose latest observation is a formalization (the kind the parser reads)'
       || (SELECT period_label FROM v_period)
  FROM (SELECT EXISTS (SELECT 1 FROM contracts c
                        WHERE c.document_id = u.document_id AND c.valid_to IS NULL)
               OR EXISTS (SELECT 1 FROM contract_quarantine q
                           WHERE q.document_id = u.document_id AND q.resolved_at IS NULL) AS in_l1
          FROM (SELECT DISTINCT ON (document_id) document_id, content
                  FROM l0_documents
                 WHERE endpoint = 'notice'
                 ORDER BY document_id, fetched_at DESC, id DESC) AS u
         WHERE btrim(substring(u.content FROM '<modalidad[^>]{0,}>([^<]{0,})<'), E' \t\n\r')
               = 'Formalización contrato'
           AND ((SELECT since IS NULL AND until IS NULL FROM v_period)
                OR u.document_id IN (SELECT document_id FROM v_published_notice
                                       WHERE day >= coalesce((SELECT since FROM v_period), '-infinity'::date)
                                         AND day < coalesce((SELECT until FROM v_period), 'infinity'::date)))) AS f
UNION ALL
SELECT 'contracts', 'awardee without a key', NULL,
       count(*) FILTER (WHERE awardee_without_key)::numeric,
       count(*)::numeric,
       'current contracts' || (SELECT period_label FROM v_period)
  FROM v_award
 WHERE (SELECT since IS NULL AND until IS NULL FROM v_period)
    OR document_id IN (SELECT document_id FROM v_published_notice
                         WHERE day >= coalesce((SELECT since FROM v_period), '-infinity'::date)
                           AND day < coalesce((SELECT until FROM v_period), 'infinity'::date))
UNION ALL
SELECT 'contracts', 'money without a key', NULL,
       coalesce(sum(lot_amount) FILTER (WHERE represents_lot AND unkeyed_lot), 0),
       coalesce(sum(lot_amount) FILTER (WHERE represents_lot), 0),
       'current awarded euros, once per lot' || (SELECT period_label FROM v_period)
  FROM v_award
 WHERE (SELECT since IS NULL AND until IS NULL FROM v_period)
    OR document_id IN (SELECT document_id FROM v_published_notice
                         WHERE day >= coalesce((SELECT since FROM v_period), '-infinity'::date)
                           AND day < coalesce((SELECT until FROM v_period), 'infinity'::date))
UNION ALL
SELECT 'contracts', 'buyer without a policy domain', NULL,
       count(*) FILTER (WHERE policy_domain = 0)::numeric,
       count(*)::numeric,
       'current buyers'
  FROM buyers WHERE current_contracts > 0
UNION ALL
SELECT 'contracts', 'summary completeness', day_window,
       stored::numeric, declared::numeric,
       '5A notices declared by the summary of the window'
  FROM (SELECT DISTINCT ON (day_window) day_window, declared, stored
          FROM boe_observations
         ORDER BY day_window, observed_at DESC) AS u
 WHERE declared IS NOT NULL
   AND ((SELECT since FROM v_period) IS NULL
        OR day_window >= to_char((SELECT since FROM v_period), 'YYYY-MM-DD') COLLATE "C")
   AND ((SELECT until FROM v_period) IS NULL
        OR day_window < to_char((SELECT until FROM v_period), 'YYYY-MM-DD') COLLATE "C")
UNION ALL
SELECT 'contracts', 'windows whose latest observation failed', NULL,
       count(*) FILTER (WHERE outcome = 'failure')::numeric,
       count(*)::numeric,
       'observed BOE windows' || (SELECT period_label FROM v_period)
  FROM (SELECT DISTINCT ON (day_window) day_window, outcome
          FROM boe_observations
         ORDER BY day_window, observed_at DESC) AS d
 WHERE ((SELECT since FROM v_period) IS NULL
        OR day_window >= to_char((SELECT since FROM v_period), 'YYYY-MM-DD') COLLATE "C")
   AND ((SELECT until FROM v_period) IS NULL
        OR day_window < to_char((SELECT until FROM v_period), 'YYYY-MM-DD') COLLATE "C")
UNION ALL
SELECT 'grants', 'grantor missing from grantors', NULL,
       count(*) FILTER (WHERE grantor_id IS NULL)::numeric,
       count(*)::numeric,
       'current grants' || (SELECT period_label FROM v_period)
  FROM v_grant_rollup
 WHERE grant_date >= coalesce((SELECT since FROM v_period), '-infinity'::date)
   AND grant_date < coalesce((SELECT until FROM v_period), 'infinity'::date)
UNION ALL
SELECT 'contracts', 'buyer missing from buyers', NULL,
       count(*) FILTER (WHERE buyer_nif IS NOT NULL
                          AND policy_domain IS NULL)::numeric,
       count(*)::numeric,
       'current contracts' || (SELECT period_label FROM v_period)
  FROM v_award
 WHERE (SELECT since IS NULL AND until IS NULL FROM v_period)
    OR document_id IN (SELECT document_id FROM v_published_notice
                         WHERE day >= coalesce((SELECT since FROM v_period), '-infinity'::date)
                           AND day < coalesce((SELECT until FROM v_period), 'infinity'::date))
UNION ALL
SELECT 'grants', 'beneficiary without an entity kind', NULL,
       count(*) FILTER (WHERE entity_kind = 'unclassified')::numeric,
       count(*)::numeric,
       'entities with a NIF'
  FROM entities WHERE nif IS NOT NULL
UNION ALL
SELECT 'grants', 'money of beneficiaries without a kind', NULL,
       (SELECT untyped_euros FROM current_rows)::numeric, (SELECT euros_with_row FROM current_rows)::numeric,
       'current aid_equivalent euros with a row in entities' || (SELECT period_label FROM v_period)
UNION ALL
SELECT 'grants', 'beneficiary missing from entities', NULL,
       (SELECT without_row FROM current_rows)::numeric, (SELECT with_nif FROM current_rows)::numeric,
       'current grants with a NIF' || (SELECT period_label FROM v_period)
UNION ALL
SELECT 'grants', 'negative delay', NULL,
       (SELECT negative_delay FROM current_rows)::numeric, (SELECT current_rows FROM current_rows)::numeric,
       'current grants' || (SELECT period_label FROM v_period)
UNION ALL
SELECT 'grants', 'windows of the month swept', month,
       swept_windows::numeric,
       days_in_month::numeric,
       'days of the award month'
  FROM v_swept_windows
 WHERE ((SELECT since FROM v_period) IS NULL
        OR month >= to_char((SELECT since FROM v_period), 'YYYY-MM') COLLATE "C")
   AND ((SELECT until FROM v_period) IS NULL
        OR month < to_char((SELECT until FROM v_period), 'YYYY-MM') COLLATE "C")
UNION ALL
SELECT 'contracts', 'contract without a buyer', NULL,
       count(*) FILTER (WHERE buyer_nif IS NULL)::numeric,
       count(*)::numeric,
       'current contracts' || (SELECT period_label FROM v_period)
  FROM v_award
 WHERE (SELECT since IS NULL AND until IS NULL FROM v_period)
    OR document_id IN (SELECT document_id FROM v_published_notice
                         WHERE day >= coalesce((SELECT since FROM v_period), '-infinity'::date)
                           AND day < coalesce((SELECT until FROM v_period), 'infinity'::date))
UNION ALL
SELECT 'contracts', 'contract without a publication date', NULL,
       count(*) FILTER (WHERE f.document_id IS NULL)::numeric,
       count(*)::numeric,
       'current contracts (without a notice in L0: outside every period)'
  FROM v_award a
  LEFT JOIN (SELECT DISTINCT document_id FROM v_published_notice) AS f
         ON f.document_id = a.document_id
UNION ALL
SELECT 'grants', 'days in dead_letter', NULL,
       count(*) FILTER (WHERE state = 'dead_letter')::numeric,
       count(*)::numeric,
       'queued BDNS days' || (SELECT period_label FROM v_period)
  FROM work_queue
 WHERE source = 'bdns'
   AND ((SELECT since FROM v_period) IS NULL
        OR day_window >= to_char((SELECT since FROM v_period), 'YYYY-MM-DD') COLLATE "C")
   AND ((SELECT until FROM v_period) IS NULL
        OR day_window < to_char((SELECT until FROM v_period), 'YYYY-MM-DD') COLLATE "C")
UNION ALL
SELECT 'contracts', 'days in dead_letter', NULL,
       count(*) FILTER (WHERE state = 'dead_letter')::numeric,
       count(*)::numeric,
       'queued BOE days' || (SELECT period_label FROM v_period)
  FROM work_queue
 WHERE source = 'boe'
   AND ((SELECT since FROM v_period) IS NULL
        OR day_window >= to_char((SELECT since FROM v_period), 'YYYY-MM-DD') COLLATE "C")
   AND ((SELECT until FROM v_period) IS NULL
        OR day_window < to_char((SELECT until FROM v_period), 'YYYY-MM-DD') COLLATE "C")
UNION ALL
SELECT 'grants', 'withdrawn records', NULL,
       (SELECT withdrawn FROM withdrawn)::numeric, (SELECT seen FROM withdrawn)::numeric,
       'BDNS records ever seen (distinct grant_code)' || (SELECT period_label FROM v_period)
UNION ALL
SELECT 'grants', 'withdrawn money', NULL,
       (SELECT withdrawn_euros FROM withdrawn)::numeric, (SELECT euros FROM withdrawn)::numeric,
       'aid_equivalent euros of the last version of every record seen' || (SELECT period_label FROM v_period)
UNION ALL
SELECT 'contracts', 'withdrawn records', NULL,
       count(*) FILTER (WHERE NOT current)::numeric,
       count(*)::numeric,
       'BOE awards ever seen (document, lot and awardee)' || (SELECT period_label FROM v_period)
  FROM (SELECT bool_or(valid_to IS NULL) AS current
          FROM contracts
         WHERE (SELECT since IS NULL AND until IS NULL FROM v_period)
            OR document_id IN (SELECT document_id FROM v_published_notice
                                 WHERE day >= coalesce((SELECT since FROM v_period), '-infinity'::date)
                                   AND day < coalesce((SELECT until FROM v_period), 'infinity'::date))
         GROUP BY document_id, coalesce(lot, '-'),
                  awardee_key(awardee_nif, awardee_raw)) AS r
UNION ALL
SELECT 'contracts', 'withdrawn money', NULL,
       coalesce(sum(euros) FILTER (WHERE NOT current), 0),
       coalesce(sum(euros) FILTER (WHERE NOT current), 0)
       + (SELECT coalesce(sum(lot_amount) FILTER (WHERE represents_lot), 0)
            FROM v_award
           WHERE (SELECT since IS NULL AND until IS NULL FROM v_period)
              OR document_id IN (SELECT document_id FROM v_published_notice
                                   WHERE day >= coalesce((SELECT since FROM v_period), '-infinity'::date)
                                     AND day < coalesce((SELECT until FROM v_period), 'infinity'::date))),
       'current awarded euros counted once per lot, plus those of the last version of each withdrawn lot'
       || (SELECT period_label FROM v_period)
  FROM (SELECT bool_or(current) AS current, max(award_amount) AS euros
          FROM (SELECT DISTINCT ON (document_id, coalesce(lot, '-'),
                                    awardee_key(awardee_nif, awardee_raw))
                       document_id, coalesce(lot, '-') AS lot, award_amount,
                       bool_or(valid_to IS NULL) OVER (
                         PARTITION BY document_id, coalesce(lot, '-'),
                                      awardee_key(awardee_nif, awardee_raw)
                       ) AS current
                  FROM contracts
                 WHERE (SELECT since IS NULL AND until IS NULL FROM v_period)
                    OR document_id IN (SELECT document_id FROM v_published_notice
                                         WHERE day >= coalesce((SELECT since FROM v_period), '-infinity'::date)
                                           AND day < coalesce((SELECT until FROM v_period), 'infinity'::date))
                 ORDER BY document_id, coalesce(lot, '-'),
                          awardee_key(awardee_nif, awardee_raw),
                          valid_from DESC, version_id DESC) AS u
         GROUP BY document_id, lot) AS l
UNION ALL
SELECT 'contracts', 'lot without a procedure', NULL,
       count(*) FILTER (WHERE represents_lot AND procedure_code IS NULL)::numeric,
       count(*) FILTER (WHERE represents_lot)::numeric,
       'current lots' || (SELECT period_label FROM v_period)
  FROM v_award
 WHERE (SELECT since IS NULL AND until IS NULL FROM v_period)
    OR document_id IN (SELECT document_id FROM v_published_notice
                         WHERE day >= coalesce((SELECT since FROM v_period), '-infinity'::date)
                           AND day < coalesce((SELECT until FROM v_period), 'infinity'::date))
UNION ALL
SELECT 'grants', 'call without a classified route', NULL,
       (SELECT unrouted FROM routes)::numeric, (SELECT calls FROM routes)::numeric,
       'calls with current grants' || (SELECT period_label FROM v_period)
UNION ALL
SELECT 'grants', 'money of calls without a route', NULL,
       (SELECT unrouted_euros FROM routes)::numeric, (SELECT euros FROM routes)::numeric,
       'current aid_equivalent euros' || (SELECT period_label FROM v_period)
UNION ALL
SELECT 'contracts', 'lot awarded at 0.00 euros', NULL,
       count(*) FILTER (WHERE represents_lot AND lot_amount = 0)::numeric,
       count(*) FILTER (WHERE represents_lot)::numeric,
       'current lots' || (SELECT period_label FROM v_period)
  FROM v_award
 WHERE (SELECT since IS NULL AND until IS NULL FROM v_period)
    OR document_id IN (SELECT document_id FROM v_published_notice
                         WHERE day >= coalesce((SELECT since FROM v_period), '-infinity'::date)
                           AND day < coalesce((SELECT until FROM v_period), 'infinity'::date))
UNION ALL
SELECT 'contracts', 'lot with several awardees', NULL,
       count(*) FILTER (WHERE represents_lot AND lot_awardees > 1)::numeric,
       count(*) FILTER (WHERE represents_lot)::numeric,
       'current lots' || (SELECT period_label FROM v_period)
  FROM v_award
 WHERE (SELECT since IS NULL AND until IS NULL FROM v_period)
    OR document_id IN (SELECT document_id FROM v_published_notice
                         WHERE day >= coalesce((SELECT since FROM v_period), '-infinity'::date)
                           AND day < coalesce((SELECT until FROM v_period), 'infinity'::date))
UNION ALL
SELECT 'contracts', 'money in shared lots', NULL,
       coalesce(sum(lot_amount) FILTER (WHERE represents_lot
                                            AND lot_awardees > 1
                                            AND NOT unkeyed_lot), 0),
       coalesce(sum(lot_amount) FILTER (WHERE represents_lot), 0),
       'current awarded euros, once per lot (a shared lot with no key at all counts under money without a key)'
       || (SELECT period_label FROM v_period)
  FROM v_award
 WHERE (SELECT since IS NULL AND until IS NULL FROM v_period)
    OR document_id IN (SELECT document_id FROM v_published_notice
                         WHERE day >= coalesce((SELECT since FROM v_period), '-infinity'::date)
                           AND day < coalesce((SELECT until FROM v_period), 'infinity'::date));

CREATE VIEW v_metric_grantor_concentration AS
SELECT 'grants'::text AS ledger,
       grantor_id,
       sum(grants)::bigint AS grants,
       count(*) AS beneficiaries,
       sum(euros) AS euros,
       max(euros) AS top1_euros,
       sum(euros) FILTER (WHERE place <= 3) AS top3_euros,
       round(sum((euros / nullif(total, 0)) ^ 2) * 10000, 2) AS hhi
FROM (SELECT grantor_id,
             key,
             count(*) AS grants,
             sum(aid_equivalent) AS euros,
             row_number() OVER (PARTITION BY grantor_id
                                ORDER BY sum(aid_equivalent) DESC, key) AS place,
             sum(sum(aid_equivalent)) OVER (PARTITION BY grantor_id) AS total
        FROM (SELECT grantor_id,
                     key,
                     aid_equivalent
                FROM v_grant_key
               WHERE grantor_id IS NOT NULL
                 AND ((SELECT since FROM v_period) IS NULL
                      OR grant_date >= (SELECT since FROM v_period))
                 AND ((SELECT until FROM v_period) IS NULL
                      OR grant_date < (SELECT until FROM v_period))) AS r
       GROUP BY grantor_id, key) AS b
GROUP BY grantor_id;

CREATE VIEW v_metric_beneficiary_dependency AS
SELECT 'grants'::text AS ledger,
       key,
       sum(grants)::bigint AS grants,
       count(*) AS grantors,
       sum(euros) AS euros,
       max(euros) AS main_grantor_euros,
       (array_agg(grantor_id ORDER BY euros DESC, grantor_id))[1]
                                AS main_grantor
FROM (SELECT key,
             grantor_id,
             count(*) AS grants,
             sum(aid_equivalent) AS euros
        FROM (SELECT grantor_id,
                     key,
                     aid_equivalent
                FROM v_grant_key
               WHERE grantor_id IS NOT NULL
                 AND ((SELECT since FROM v_period) IS NULL
                      OR grant_date >= (SELECT since FROM v_period))
                 AND ((SELECT until FROM v_period) IS NULL
                      OR grant_date < (SELECT until FROM v_period))) AS r
       GROUP BY key, grantor_id) AS p
GROUP BY key;

CREATE VIEW v_metric_repeated_pairs AS
SELECT 'grants'::text AS ledger,
       grantor_id,
       key,
       count(*) AS grants,
       count(DISTINCT date_trunc('month', grant_date)) AS distinct_months,
       sum(aid_equivalent) AS euros
FROM (SELECT grantor_id,
             key,
             grant_date,
             aid_equivalent
        FROM v_grant_key
       WHERE grantor_id IS NOT NULL
         AND ((SELECT since FROM v_period) IS NULL
              OR grant_date >= (SELECT since FROM v_period))
         AND ((SELECT until FROM v_period) IS NULL
              OR grant_date < (SELECT until FROM v_period))) AS r
GROUP BY grantor_id, key;

CREATE VIEW v_metric_overlap AS
SELECT 'contracts'::text AS ledger,
       k.nif,
       k.contracts,
       k.contracts_euros,
       g.grants,
       g.euros AS grants_euros,
       k.shared_euros
FROM (SELECT upper(awardee_nif) AS nif,
             count(*) AS contracts,
             coalesce(sum(own_amount), 0) AS contracts_euros,
             coalesce(sum(lot_amount) FILTER (WHERE lot_awardees > 1), 0)
                                       AS shared_euros
        FROM v_award
       WHERE NOT awardee_without_key
         AND ((SELECT since IS NULL AND until IS NULL FROM v_period)
              OR document_id IN (SELECT document_id FROM v_published_notice
                                   WHERE day >= coalesce((SELECT since FROM v_period), '-infinity'::date)
                                     AND day < coalesce((SELECT until FROM v_period), 'infinity'::date)))
       GROUP BY upper(awardee_nif)) AS k
JOIN (SELECT entity_nif AS nif,
             count(*) AS grants,
             sum(aid_equivalent) AS euros
        FROM v_grant_key
       WHERE entity_nif IS NOT NULL
         AND ((SELECT since FROM v_period) IS NULL
              OR grant_date >= (SELECT since FROM v_period))
         AND ((SELECT until FROM v_period) IS NULL
              OR grant_date < (SELECT until FROM v_period))
       GROUP BY entity_nif) AS g ON g.nif = k.nif;

CREATE FUNCTION search_entities(text text)
RETURNS TABLE (
  key text,
  nif text,
  preferred_name text,
  matching_spellings bigint,
  matching_occurrences bigint
)
LANGUAGE sql STABLE
AS $$
  WITH by_spelling AS (
    SELECT n.entity_key, count(*) AS spellings, sum(n.occurrences) AS occurrences
    FROM entity_names n
    WHERE to_tsvector('spanish', normalize_search(n.name_raw))
          @@ plainto_tsquery('spanish', normalize_search($1))
    GROUP BY n.entity_key
  ),
  by_name AS (
    SELECT p.key
    FROM entities p
    WHERE to_tsvector('spanish', normalize_search(p.preferred_name))
          @@ plainto_tsquery('spanish', normalize_search($1))
  )
  SELECT e.key, e.nif, e.preferred_name,
         coalesce(g.spellings, 0), coalesce(g.occurrences, 0)
  FROM entities e
  LEFT JOIN by_spelling g ON g.entity_key = e.key
  WHERE e.key IN (SELECT entity_key FROM by_spelling
                    UNION ALL
                    SELECT key FROM by_name)
  ORDER BY 5 DESC, 1
$$;

CREATE FUNCTION search_grantors(text text)
RETURNS TABLE (
  id bigint,
  level1 text,
  level2 text,
  level3 text,
  matching_spellings bigint
)
LANGUAGE sql STABLE
AS $$
  SELECT c.id, c.level1, c.level2, c.level3, count(*)
  FROM grantors c
  JOIN grantor_spellings g ON g.grantor_id = c.id
  WHERE to_tsvector('spanish', normalize_search(
          g.level1_raw || ' ' || coalesce(g.level2_raw, '') || ' ' || coalesce(g.level3_raw, '')))
        @@ plainto_tsquery('spanish', normalize_search($1))
  GROUP BY c.id, c.level1, c.level2, c.level3
  ORDER BY 5 DESC, 1
$$;

CREATE FUNCTION search_buyers(text text)
RETURNS TABLE (
  buyer_nif text,
  matching_spellings bigint
)
LANGUAGE sql STABLE
AS $$
  SELECT g.buyer_nif, count(*)
  FROM buyer_spellings g
  WHERE to_tsvector('spanish', normalize_search(g.buyer_raw))
        @@ plainto_tsquery('spanish', normalize_search($1))
  GROUP BY g.buyer_nif
  ORDER BY 2 DESC, 1
$$;

CREATE FUNCTION search_calls(text text)
RETURNS TABLE (
  call_id bigint,
  call_title text,
  grants bigint
)
LANGUAGE sql STABLE
AS $$
  SELECT c.call_id, c.call_title, count(*)
  FROM grants c
  WHERE c.valid_to IS NULL
    AND to_tsvector('spanish', normalize_search(
          c.call_title || ' ' || coalesce(c.co_official_description, '')))
        @@ plainto_tsquery('spanish', normalize_search($1))
  GROUP BY c.call_id, c.call_title
  ORDER BY 3 DESC, 1, 2
$$;

CREATE FUNCTION search_awardees(text text)
RETURNS TABLE (
  key text,
  nif text,
  name text,
  matching_spellings bigint,
  awards bigint,
  with_dossier boolean,
  document_id text,
  lot text
)
LANGUAGE sql STABLE
AS $$
  WITH matching AS (
    SELECT c.document_id, c.lot, c.awardee_raw, c.awardee_nif,
           (c.awardee_nif IS NOT NULL
            AND c.awardee_nif NOT LIKE '%*%') AS is_complete
    FROM contracts c
    WHERE c.valid_to IS NULL
      AND to_tsvector('spanish', normalize_search(c.awardee_raw))
          @@ plainto_tsquery('spanish', normalize_search($1))
  ),
  by_spelling AS (
    SELECT upper(awardee_nif) AS uppercase_nif, awardee_raw, count(*) AS occurrences
    FROM matching
    WHERE is_complete
    GROUP BY 1, 2
  ),
  by_nif AS (
    SELECT uppercase_nif,
           count(*) AS spellings,
           sum(occurrences)::bigint AS rows,
           (array_agg(awardee_raw
                      ORDER BY occurrences DESC, awardee_raw COLLATE "C"))[1] AS preferred
    FROM by_spelling
    GROUP BY uppercase_nif
  )
  SELECT r.*
  FROM (
    SELECT 'nif:' || uppercase_nif, uppercase_nif, preferred, spellings, rows,
           true, NULL::text, NULL::text
    FROM by_nif
    UNION ALL
    SELECT NULL::text, awardee_nif, awardee_raw, 1::bigint, 1::bigint,
           false, document_id, lot
    FROM matching
    WHERE NOT is_complete
  ) AS r (key, nif, name, matching_spellings, awards, with_dossier,
          document_id, lot)
  ORDER BY r.awards DESC, r.with_dossier DESC, r.key, r.name COLLATE "C",
           r.nif, r.document_id, r.lot
$$;

-- Stored figures: each `mv_<x>` holds the rows of `v_<x>` with no period. Only a migration or pg_restore fills them.
CREATE MATERIALIZED VIEW mv_metric_composition AS SELECT * FROM v_metric_composition;
CREATE MATERIALIZED VIEW mv_metric_month_end AS SELECT * FROM v_metric_month_end;
CREATE MATERIALIZED VIEW mv_metric_buyer_concentration AS SELECT * FROM v_metric_buyer_concentration;
CREATE MATERIALIZED VIEW mv_metric_buyer_concentration_top3 AS SELECT * FROM v_metric_buyer_concentration_top3;
CREATE MATERIALIZED VIEW mv_metric_awardee_dependency AS SELECT * FROM v_metric_awardee_dependency;
CREATE MATERIALIZED VIEW mv_metric_buyer_awardee_pairs AS SELECT * FROM v_metric_buyer_awardee_pairs;
CREATE MATERIALIZED VIEW mv_metric_procedure AS SELECT * FROM v_metric_procedure;
CREATE MATERIALIZED VIEW mv_metric_cpv AS SELECT * FROM v_metric_cpv;
CREATE MATERIALIZED VIEW mv_metric_route AS SELECT * FROM v_metric_route;
CREATE MATERIALIZED VIEW mv_coverage AS SELECT * FROM v_coverage;
CREATE MATERIALIZED VIEW mv_coverage_pages AS SELECT * FROM v_coverage_pages;
CREATE MATERIALIZED VIEW mv_metric_grantor_concentration AS SELECT * FROM v_metric_grantor_concentration;
CREATE MATERIALIZED VIEW mv_metric_beneficiary_dependency AS SELECT * FROM v_metric_beneficiary_dependency;
CREATE MATERIALIZED VIEW mv_metric_repeated_pairs AS SELECT * FROM v_metric_repeated_pairs;
CREATE MATERIALIZED VIEW mv_metric_overlap AS SELECT * FROM v_metric_overlap;
CREATE MATERIALIZED VIEW mv_metric_sme AS SELECT * FROM v_metric_sme;

-- Search indexes.
CREATE INDEX entity_names_search_idx ON entity_names
    USING gin (to_tsvector('spanish'::regconfig, normalize_search(name_raw)));
CREATE INDEX contracts_search_idx ON contracts
    USING gin (to_tsvector('spanish'::regconfig, normalize_search(awardee_raw))) WHERE (valid_to IS NULL);
CREATE UNIQUE INDEX contracts_single_current ON contracts
    USING btree (document_id, COALESCE(lot, '-'::text), awardee_key(awardee_nif, awardee_raw)) WHERE (valid_to IS NULL);
CREATE INDEX entities_search_idx ON entities
    USING gin (to_tsvector('spanish'::regconfig, normalize_search(preferred_name)));
CREATE INDEX grantor_spellings_search_idx ON grantor_spellings
    USING gin (to_tsvector('spanish'::regconfig, normalize_search(((((level1_raw || ' '::text) || COALESCE(level2_raw, ''::text)) || ' '::text) || COALESCE(level3_raw, ''::text)))));
CREATE INDEX buyer_spellings_search_idx ON buyer_spellings
    USING gin (to_tsvector('spanish'::regconfig, normalize_search(buyer_raw)));
CREATE INDEX grants_search_idx ON grants
    USING gin (to_tsvector('spanish'::regconfig, normalize_search(((call_title || ' '::text) || COALESCE(co_official_description, ''::text))))) WHERE (valid_to IS NULL);
