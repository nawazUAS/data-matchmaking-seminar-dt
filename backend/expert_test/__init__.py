"""Expertentestmodus: zehn vorgegebene Forschungsfragen, Persistenz aller Workflow-Schritte und Fragebogen.

Der Modus wird ausschließlich per Backend-Konfiguration (`EXPERT_TEST_MODE`) aktiviert. Er ergänzt den
bestehenden Workflow (`/api/analyze/stream`, `/api/recommend`) um Aufzeichnung und Steuerung; es gibt keinen
zweiten Workflow.
"""
