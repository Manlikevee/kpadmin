"""Project package initialization."""

# PyMySQL provides a pure-Python MySQLdb-compatible driver for cPanel hosts
# where compiling mysqlclient is not allowed.
try:
    import pymysql
except ImportError:
    pass
else:
    pymysql.install_as_MySQLdb()
