# Copyright (c) 2022
# MKS Plugin is released under the terms of the AGPLv3 or higher.

import re

from UM.Logger import Logger

DEFAULT_UPDATE_INTERVAL = 2
MAX_UPDATE_INTERVAL = 60
# -1 turns off the reconnect after the connection is lost
NO_RECONNECT = -1
# Commands followed by a file name, a printer name or a message
CASE_SENSITIVE_COMMANDS = frozenset(
    ("M16", "M23", "M28", "M30", "M32", "M33", "M117", "M118", "M550", "M928"))

def parse_update_interval(value: object) -> int:
    # The value comes from the printer metadata as text, so it is checked here, not in the UI.
    try:
        interval = int(value)
    except (TypeError, ValueError):
        interval = None
    if interval is not None and (interval == NO_RECONNECT or 1 <= interval <= MAX_UPDATE_INTERVAL):
        return interval
    if value not in (None, ""):
        Logger.log("w", "Invalid update interval %s, using the default %d." %
                   (value, DEFAULT_UPDATE_INTERVAL))
    return DEFAULT_UPDATE_INTERVAL

def format_manual_command(command: str) -> str:
    command = command.strip()
    # All digits are matched, so that M300 is not taken for M30
    match = re.match(r"[A-Za-z]\d+", command)
    if match and match.group().upper() in CASE_SENSITIVE_COMMANDS:
        name, text = match.group().upper(), command[match.end():]
        if name == "M32" and "!" in text:
            # The parameters are before the "!". A printer that ignores a lower case s60 starts
            # the print at the beginning of the file.
            parameters, path = text.split("!", 1)
            text = parameters.upper() + "!" + path
        return name + text
    # Not every command keeps its case: many printers do not understand lower case parameters
    return command.upper()

def generate_new_filename(existing_files, current_filename, max_len):
    Logger.log("d", "Starting generating new file name. Current name: %s, max len: %d, existing files on SD card: %s." % (current_filename, max_len, ", ".join(existing_files)))

    filename, file_extension = split_extension(current_filename)

    i = 1
    new_filename = truncate(filename, max_len - len(file_extension)) + file_extension
    while file_exists(existing_files, new_filename):
        suffics = str(i) + file_extension
        new_filename = truncate(filename, max_len - len(suffics)) + suffics
        i += 1

    Logger.log("d", "Successfully generated new file name: %s." % new_filename)
    return new_filename

def file_exists(existing_files, filename):
    # SD cards do not distinguish between upper and lower case
    return filename.lower() in (existing.lower() for existing in existing_files)

def split_extension(filename):
    last_dot_index = filename.rfind(".")
    if last_dot_index >= 0:
        name = filename[:last_dot_index]
        extension = filename[last_dot_index:]
    else:
        name = filename
        extension = ""
        
    return name, extension

def truncate(str, max_len):
    if len(str) > max_len:
        number_of_last_chars_to_remove = len(str) - max_len
        cut_str = str[:-number_of_last_chars_to_remove]
        return cut_str
    else:
        return str

def contains_chinese(filename):
    Logger.log("d", "Check filename %s for containing chinese letters." % filename)
    return False

def contains_cyrillic(filename, alphabet=set('абвгдеёжзийклмнопрстуфхцчшщъыьэюя')):
    return not alphabet.isdisjoint(filename.lower())

def transliterate(name):
    dictionary = {'а':'a','б':'b','в':'v','г':'g','д':'d','е':'e','ё':'yo',
      'ж':'zh','з':'z','и':'i','й':'i','к':'k','л':'l','м':'m','н':'n',
      'о':'o','п':'p','р':'r','с':'s','т':'t','у':'u','ф':'f','х':'h',
      'ц':'c','ч':'ch','ш':'sh','щ':'sch','ъ':'','ы':'y','ь':'','э':'e',
      'ю':'u','я':'ya', 'А':'A','Б':'B','В':'V','Г':'G','Д':'D','Е':'E','Ё':'YO',
      'Ж':'ZH','З':'Z','И':'I','Й':'I','К':'K','Л':'L','М':'M','Н':'N',
      'О':'O','П':'P','Р':'R','С':'S','Т':'T','У':'U','Ф':'F','Х':'H',
      'Ц':'C','Ч':'CH','Ш':'SH','Щ':'SCH','Ъ':'','Ы':'y','Ь':'','Э':'E',
      'Ю':'U','Я':'YA',',':'','?':'',' ':'_','~':'','!':'','@':'','#':'',
      '$':'','%':'','^':'','&':'','*':'','(':'',')':'','-':'','=':'','+':'',
      ':':'',';':'','<':'','>':'','\'':'','"':'','\\':'','/':'','№':'',
      '[':'',']':'','{':'','}':'','ґ':'','ї':'', 'є':'','Ґ':'g','Ї':'i',
      'Є':'e', '—':''}

    for key in dictionary:
        name = name.replace(key, dictionary[key])
    return name

