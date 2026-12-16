from blp1 import ApiBB

if __name__ == '__main__':
    api = ApiBB()
    a = api.get_field_data(['ACB VN Equity'], flds = ['PX_LAST'])
