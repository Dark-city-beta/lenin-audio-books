from src.role_assigner import extract_speaker_smart, extract_subject_from_clause

t = "тихо ответил Павка и вопросительно взглянул на Фросю."
print("smart:", extract_speaker_smart(t, is_leading=False))
print("clause:", extract_subject_from_clause(t))
